from datetime import datetime
from ipaddress import IPv4Address, IPv6Address
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, LargeBinary, String, text
from sqlalchemy.dialects.postgresql import CITEXT, INET
from sqlalchemy.orm import Mapped, mapped_column

from verity.db import Base, TimestampMixin, utc_timestamp


class UserRow(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role = 'owner'", name="role"),
        CheckConstraint("status IN ('active', 'disabled')", name="status"),
        # Single-user deployment (ADR-0012): at most one row can have role 'owner'.
        Index("uq_users_single_owner", "role", unique=True),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(CITEXT, unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(20), server_default=text("'owner'"))
    password_hash: Mapped[str] = mapped_column(String(255))
    timezone: Mapped[str] = mapped_column(String(64), server_default=text("'UTC'"))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'active'"))
    failed_login_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_failed_login_at: Mapped[datetime | None] = utc_timestamp(nullable=True)


class DeviceRow(Base):
    __tablename__ = "devices"
    __table_args__ = (CheckConstraint("kind IN ('android', 'cli', 'script')", name="kind"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    token_prefix: Mapped[str] = mapped_column(String(16))
    user_agent: Mapped[str | None] = mapped_column(String(300))
    # psycopg returns INET values as ipaddress objects; strings are accepted on write.
    last_ip: Mapped[IPv4Address | IPv6Address | str | None] = mapped_column(INET)
    last_used_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)
    revoked_at: Mapped[datetime | None] = utc_timestamp(nullable=True)
