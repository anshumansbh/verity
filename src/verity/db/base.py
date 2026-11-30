"""Declarative base with deterministic constraint names (needed for reliable migrations)."""

from datetime import datetime

from sqlalchemy import DateTime, MetaData, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utc_timestamp(*, nullable: bool = False, default_now: bool = False) -> Mapped[datetime]:
    """A ``timestamptz`` column; ``default_now`` adds a ``now()`` server default."""
    return mapped_column(
        DateTime(timezone=True),
        nullable=nullable,
        server_default=func.now() if default_now else None,
    )


class TimestampMixin:
    created_at: Mapped[datetime] = utc_timestamp(default_now=True)
    updated_at: Mapped[datetime] = utc_timestamp(default_now=True)
