"""Async engine and session factory (SQLAlchemy 2 + psycopg 3)."""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

import psycopg
import structlog
from psycopg import sql
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from verity.config import DatabaseSettings

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Database:
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        """Unit of work: commit on success, roll back on any exception."""
        async with self.sessions() as session, session.begin():
            yield session

    async def dispose(self) -> None:
        await self.engine.dispose()


def create_database(settings: DatabaseSettings) -> Database:
    engine = create_async_engine(
        settings.url.get_secret_value(),
        pool_size=settings.pool_size,
        max_overflow=settings.max_overflow,
        pool_timeout=settings.pool_timeout_s,
        pool_pre_ping=True,
        echo=settings.echo,
        connect_args={"connect_timeout": max(1, round(settings.connect_timeout_s))},
    )
    return Database(
        engine=engine,
        sessions=async_sessionmaker(engine, expire_on_commit=False),
    )


async def notify(session: AsyncSession, channel: str, payload: str = "") -> None:
    """Send a PostgreSQL notification when the caller's transaction commits."""
    await session.execute(text("SELECT pg_notify(:c, :p)"), {"c": channel, "p": payload})


async def listen(
    db: Database,
    handlers: dict[str, Callable[[str], None]],
    stop: asyncio.Event,
    *,
    retry_s: float = 2.0,
    on_connect: Callable[[], None] | None = None,
) -> None:
    """LISTEN on ``handlers``' channels until ``stop``; reconnects after failures.
    Notifications are wake-up hints only: callers must also poll, since notifications
    sent while disconnected are lost."""
    dsn = db.engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    while not stop.is_set():
        try:
            async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
                for channel in handlers:
                    await conn.execute(sql.SQL("LISTEN {}").format(sql.Identifier(channel)))
                if on_connect is not None:
                    on_connect()
                while not stop.is_set():
                    async for note in conn.notifies(timeout=1.0):
                        handler = handlers.get(note.channel)
                        if handler is not None:
                            handler(note.payload)
        except (psycopg.Error, OSError):
            log.warning("db.listen_failed", channels=sorted(handlers), retry_s=retry_s)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=retry_s)
