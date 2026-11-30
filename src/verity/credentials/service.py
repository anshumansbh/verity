"""CredentialVault: store, use, delete and re-key secrets. Every access is audited."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verity.audit import AuditLog
from verity.credentials.crypto import Keyring, Sealed
from verity.credentials.models import CredentialRow
from verity.kernel.errors import NotFoundError
from verity.kernel.ids import new_id

SYSTEM_ACTOR = "system"


def _aad(credential_id: UUID, owner_ref: str, kind: str) -> bytes:
    return f"{credential_id}|{owner_ref}|{kind}".encode()


def _sealed(row: CredentialRow) -> Sealed:
    return Sealed(row.ciphertext, row.nonce, row.wrapped_dek, row.kek_id)


@dataclass(frozen=True)
class CredentialInfo:
    """Metadata only — never the secret."""

    id: UUID
    owner_ref: str
    kind: str
    kek_id: str
    expires_at: datetime | None
    updated_at: datetime


class CredentialVault:
    def __init__(self, keyring: Keyring, audit: AuditLog) -> None:
        self._keyring = keyring
        self._audit = audit

    async def store(
        self,
        session: AsyncSession,
        *,
        owner_ref: str,
        kind: str,
        secret: bytes,
        user_id: UUID | None = None,
        expires_at: datetime | None = None,
        actor: str = SYSTEM_ACTOR,
    ) -> UUID:
        """Create or replace the secret for (owner_ref, kind). A new DEK is used each time."""
        row = await self._get(session, owner_ref, kind, for_update=True)
        if row is None:
            row = CredentialRow(id=new_id(), owner_ref=owner_ref, kind=kind)
            session.add(row)
        sealed = self._keyring.seal(secret, _aad(row.id, owner_ref, kind))
        row.user_id = user_id
        row.ciphertext, row.nonce = sealed.ciphertext, sealed.nonce
        row.wrapped_dek, row.kek_id = sealed.wrapped_dek, sealed.kek_id
        row.expires_at = expires_at
        row.updated_at = datetime.now(UTC)
        await session.flush()
        await self._audit.record(
            session, actor=actor, action="credential.stored", target=f"{owner_ref}#{kind}"
        )
        return row.id

    @asynccontextmanager
    async def use(
        self, session: AsyncSession, *, owner_ref: str, kind: str, actor: str = SYSTEM_ACTOR
    ) -> AsyncIterator[bytes]:
        """Yield the plaintext for the duration of the block. Raises NotFoundError."""
        row = await self._get(session, owner_ref, kind)
        if row is None:
            raise NotFoundError(f"No credential {kind!r} for {owner_ref!r}.")
        plaintext = self._keyring.open(_sealed(row), _aad(row.id, owner_ref, kind))
        await self._audit.record(
            session, actor=actor, action="credential.accessed", target=f"{owner_ref}#{kind}"
        )
        try:
            yield plaintext
        finally:
            del plaintext

    async def delete(
        self, session: AsyncSession, *, owner_ref: str, kind: str, actor: str = SYSTEM_ACTOR
    ) -> bool:
        result = await session.execute(
            delete(CredentialRow).where(
                CredentialRow.owner_ref == owner_ref, CredentialRow.kind == kind
            )
        )
        deleted = bool(getattr(result, "rowcount", 0))
        if deleted:
            await self._audit.record(
                session, actor=actor, action="credential.deleted", target=f"{owner_ref}#{kind}"
            )
        return deleted

    async def info(self, session: AsyncSession, *, owner_ref: str, kind: str) -> CredentialInfo:
        row = await self._get(session, owner_ref, kind)
        if row is None:
            raise NotFoundError(f"No credential {kind!r} for {owner_ref!r}.")
        return CredentialInfo(
            row.id, row.owner_ref, row.kind, row.kek_id, row.expires_at, row.updated_at
        )

    async def rotate_kek(self, session: AsyncSession, *, actor: str = SYSTEM_ACTOR) -> int:
        """Re-wrap every DEK not under the active KEK. Returns the number re-wrapped."""
        rows = (
            await session.execute(
                select(CredentialRow)
                .where(CredentialRow.kek_id != self._keyring.active_id)
                .with_for_update()
            )
        ).scalars()
        count = 0
        for row in rows:
            new = self._keyring.rewrap(_sealed(row), _aad(row.id, row.owner_ref, row.kind))
            row.wrapped_dek, row.kek_id = new.wrapped_dek, new.kek_id
            count += 1
        await session.flush()
        await self._audit.record(
            session,
            actor=actor,
            action="credential.kek_rotated",
            details={"rewrapped": count, "active_key_id": self._keyring.active_id},
        )
        return count

    async def count_by_key(self, session: AsyncSession) -> dict[str, int]:
        rows = await session.execute(
            select(CredentialRow.kek_id, func.count()).group_by(CredentialRow.kek_id)
        )
        return {kek_id: count for kek_id, count in rows.tuples()}

    async def _get(
        self, session: AsyncSession, owner_ref: str, kind: str, *, for_update: bool = False
    ) -> CredentialRow | None:
        stmt = select(CredentialRow).where(
            CredentialRow.owner_ref == owner_ref, CredentialRow.kind == kind
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await session.execute(stmt)).scalar_one_or_none()
