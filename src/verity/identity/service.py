"""Identity use cases: owner account, device login, token authentication, revocation."""

from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from verity.audit import AuditLog
from verity.config import AuthSettings
from verity.db import Database
from verity.events import EventBus
from verity.identity import passwords, tokens
from verity.identity.models import DeviceRow, UserRow
from verity.identity.schemas import (
    Device,
    DeviceInfo,
    DeviceLogin,
    DeviceRegistered,
    DeviceRevoked,
    Principal,
    User,
    UserCreated,
)
from verity.kernel.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    RateLimitedError,
    ValidationFailedError,
)
from verity.kernel.ids import new_id

LAST_USED_RESOLUTION = timedelta(minutes=5)
_INVALID_LOGIN = "Invalid email or password."


class _LoginOutcome(Enum):
    OK = auto()
    BAD_CREDENTIALS = auto()
    THROTTLED = auto()


def login_delay_s(failed_attempts: int, settings: AuthSettings) -> int:
    """Seconds an account must wait before the next attempt after ``failed_attempts``."""
    over = failed_attempts - settings.login_free_attempts
    if over < 0:
        return 0
    return int(min(2**over, settings.login_max_delay_s))


class IdentityService:
    def __init__(
        self, db: Database, audit: AuditLog, events: EventBus, settings: AuthSettings
    ) -> None:
        self._db = db
        self._audit = audit
        self._events = events
        self._settings = settings

    # ------------------------------------------------------------------ owner account
    async def create_owner(
        self, *, email: str, password: str, display_name: str, timezone: str = "UTC"
    ) -> User:
        self._check_password_policy(password)
        async with self._db.transaction() as session:
            if (await session.execute(select(func.count()).select_from(UserRow))).scalar_one():
                raise ConflictError("An owner account already exists.")
            row = UserRow(
                id=new_id(),
                email=email.strip(),
                display_name=display_name.strip(),
                password_hash=passwords.hash_password(password),
                timezone=timezone,
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            await self._audit.record(
                session, actor="admin-cli", action="user.created", target=f"user:{row.id}"
            )
            await self._events.publish(session, UserCreated(user_id=row.id))
            return User.model_validate(row)

    async def set_password(self, *, email: str, password: str, revoke_devices: bool = False) -> int:
        """Change the password. Devices stay signed in unless ``revoke_devices``.
        Returns the number of devices revoked."""
        self._check_password_policy(password)
        async with self._db.transaction() as session:
            user = await self._user_by_email(session, email, for_update=True)
            if user is None:
                raise NotFoundError("No account with that email.")
            user.password_hash = passwords.hash_password(password)
            user.failed_login_count = 0
            user.last_failed_login_at = None
            await self._audit.record(
                session,
                actor="admin-cli",
                action="user.password_changed",
                target=f"user:{user.id}",
                details={"revoke_devices": revoke_devices},
            )
            return await self._revoke_all(session, user.id, "admin-cli") if revoke_devices else 0

    # ------------------------------------------------------------------ login
    async def login(
        self, *, email: str, password: str, device: DeviceInfo, ip: str | None
    ) -> DeviceLogin:
        outcome, result, retry_after = await self._attempt_login(email, password, device, ip)
        if outcome is _LoginOutcome.THROTTLED:
            raise RateLimitedError(
                "Too many failed login attempts. Try again later.", retry_after_s=retry_after
            )
        if outcome is _LoginOutcome.BAD_CREDENTIALS or result is None:
            raise AuthenticationError(_INVALID_LOGIN)
        return result

    async def _attempt_login(
        self, email: str, password: str, info: DeviceInfo, ip: str | None
    ) -> tuple[_LoginOutcome, DeviceLogin | None, int]:
        # Failure bookkeeping must commit, so outcomes are returned and raised afterwards.
        now = datetime.now(UTC)
        async with self._db.transaction() as session:
            user = await self._user_by_email(session, email, for_update=True)
            if user is None or user.status != "active":
                passwords.burn_verification_time(password)
                await self._audit.record(
                    session,
                    actor=f"ip:{ip}",
                    action="auth.failed",
                    outcome="failure",
                    details={"reason": "unknown_or_disabled_account"},
                )
                return _LoginOutcome.BAD_CREDENTIALS, None, 0

            delay = login_delay_s(user.failed_login_count, self._settings)
            if delay and user.last_failed_login_at is not None:
                wait = (user.last_failed_login_at + timedelta(seconds=delay) - now).total_seconds()
                if wait > 0:
                    await self._audit.record(
                        session,
                        actor=f"ip:{ip}",
                        action="auth.throttled",
                        outcome="denied",
                        target=f"user:{user.id}",
                    )
                    return _LoginOutcome.THROTTLED, None, max(1, int(wait + 0.999))

            if not passwords.verify_password(user.password_hash, password):
                user.failed_login_count += 1
                user.last_failed_login_at = now
                await self._audit.record(
                    session,
                    actor=f"ip:{ip}",
                    action="auth.failed",
                    outcome="failure",
                    target=f"user:{user.id}",
                    details={"consecutive_failures": user.failed_login_count},
                )
                return _LoginOutcome.BAD_CREDENTIALS, None, 0

            user.failed_login_count = 0
            user.last_failed_login_at = None
            if passwords.needs_rehash(user.password_hash):
                user.password_hash = passwords.hash_password(password)
            token, token_hash = tokens.new_device_token()
            device = DeviceRow(
                id=new_id(),
                user_id=user.id,
                name=info.name,
                kind=info.kind,
                token_hash=token_hash,
                token_prefix=tokens.display_prefix(token),
                user_agent=info.user_agent,
                last_ip=ip,
                last_used_at=now,
            )
            session.add(device)
            await session.flush()
            await session.refresh(device)
            await self._audit.record(
                session,
                actor=f"device:{device.id}",
                action="auth.login",
                target=f"user:{user.id}",
                details={"device_kind": info.kind, "device_name": info.name, "ip": ip},
            )
            await self._events.publish(
                session,
                DeviceRegistered(user_id=user.id, device_id=device.id, kind=info.kind),
            )
            return (
                _LoginOutcome.OK,
                DeviceLogin(
                    user=User.model_validate(user),
                    device=Device.model_validate(device),
                    token=token,
                ),
                0,
            )

    # ------------------------------------------------------------------ authentication
    async def authenticate(self, token: str, *, ip: str | None = None) -> Principal:
        if not tokens.is_well_formed(token):
            raise AuthenticationError("Invalid or revoked token.")
        now = datetime.now(UTC)
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    select(DeviceRow, UserRow)
                    .join(UserRow, UserRow.id == DeviceRow.user_id)
                    .where(
                        DeviceRow.token_hash == tokens.hash_token(token),
                        DeviceRow.revoked_at.is_(None),
                        UserRow.status == "active",
                    )
                )
            ).one_or_none()
            if row is None:
                raise AuthenticationError("Invalid or revoked token.")
            device, user = row._tuple()
            stale = device.last_used_at is None or now - device.last_used_at > LAST_USED_RESOLUTION
            ip_changed = ip is not None and str(device.last_ip) != ip
            if stale or ip_changed:
                await session.execute(
                    update(DeviceRow)
                    .where(DeviceRow.id == device.id)
                    .values(last_used_at=now, last_ip=ip)
                )
            return Principal(user=User.model_validate(user), device_id=device.id)

    # ------------------------------------------------------------------ devices
    async def list_devices(self, user_id: UUID, *, include_revoked: bool = False) -> list[Device]:
        async with self._db.sessions() as session:
            stmt = select(DeviceRow).where(DeviceRow.user_id == user_id)
            if not include_revoked:
                stmt = stmt.where(DeviceRow.revoked_at.is_(None))
            rows = (await session.execute(stmt.order_by(DeviceRow.created_at))).scalars()
            return [Device.model_validate(r) for r in rows]

    async def revoke_device(self, user_id: UUID, device_id: UUID, *, actor: str) -> None:
        async with self._db.transaction() as session:
            device = (
                await session.execute(
                    select(DeviceRow)
                    .where(DeviceRow.id == device_id, DeviceRow.user_id == user_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if device is None:
                raise NotFoundError("No such device.")
            if device.revoked_at is not None:
                return
            device.revoked_at = datetime.now(UTC)
            await self._audit.record(
                session, actor=actor, action="device.revoked", target=f"device:{device.id}"
            )
            await self._events.publish(session, DeviceRevoked(user_id=user_id, device_id=device.id))

    async def revoke_all_devices(self, user_id: UUID, *, actor: str) -> int:
        async with self._db.transaction() as session:
            return await self._revoke_all(session, user_id, actor)

    async def owner(self) -> User | None:
        async with self._db.sessions() as session:
            row = (await session.execute(select(UserRow).limit(1))).scalar_one_or_none()
            return None if row is None else User.model_validate(row)

    # ------------------------------------------------------------------ helpers
    async def _revoke_all(self, session: AsyncSession, user_id: UUID, actor: str) -> int:
        devices = (
            await session.execute(
                select(DeviceRow)
                .where(DeviceRow.user_id == user_id, DeviceRow.revoked_at.is_(None))
                .with_for_update()
            )
        ).scalars()
        now = datetime.now(UTC)
        count = 0
        for device in devices:
            device.revoked_at = now
            count += 1
            await self._events.publish(session, DeviceRevoked(user_id=user_id, device_id=device.id))
        await self._audit.record(
            session,
            actor=actor,
            action="device.revoked_all",
            target=f"user:{user_id}",
            details={"count": count},
        )
        return count

    async def _user_by_email(
        self, session: AsyncSession, email: str, *, for_update: bool = False
    ) -> UserRow | None:
        stmt = select(UserRow).where(UserRow.email == email.strip())
        if for_update:
            stmt = stmt.with_for_update()
        return (await session.execute(stmt)).scalar_one_or_none()

    def _check_password_policy(self, password: str) -> None:
        if len(password) < self._settings.min_password_length:
            raise ValidationFailedError(
                f"Password must be at least {self._settings.min_password_length} characters."
            )
        if len(password) > 1024:
            raise ValidationFailedError("Password is too long.")
