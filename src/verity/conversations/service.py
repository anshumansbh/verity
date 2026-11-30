"""Conversations and their message history. Messages store canonical llm parts,
including provider blocks (kept for tool loops in M5; not shown to clients)."""

from datetime import UTC, datetime
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from verity.conversations.models import ConversationRow, MessageRow
from verity.conversations.schemas import Channel, Conversation, StoredMessage
from verity.db import Database
from verity.kernel.errors import NotFoundError
from verity.kernel.ids import new_id
from verity.llm import Message
from verity.llm.types import Part

_parts = TypeAdapter(tuple[Part, ...])
TITLE_CHARS = 80


def _to_stored(row: MessageRow) -> StoredMessage:
    return StoredMessage(
        id=row.id,
        conversation_id=row.conversation_id,
        run_id=row.run_id,
        message=Message(role=row.role, parts=_parts.validate_python(row.parts)),
        model=row.model,
        stop_reason=row.stop_reason,
        created_at=row.created_at,
    )


def title_from(text: str) -> str | None:
    line = " ".join(text.split())
    if not line:
        return None
    return line if len(line) <= TITLE_CHARS else line[: TITLE_CHARS - 1].rstrip() + "…"


class ConversationService:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def create(
        self, user_id: UUID, *, channel: Channel, title: str | None = None
    ) -> Conversation:
        async with self._db.transaction() as session:
            row = ConversationRow(id=new_id(), user_id=user_id, channel=channel, title=title)
            session.add(row)
            await session.flush()
            await session.refresh(row)
            return Conversation.model_validate(row)

    async def get(self, user_id: UUID, conversation_id: UUID) -> Conversation:
        async with self._db.sessions() as session:
            return Conversation.model_validate(await self._row(session, user_id, conversation_id))

    async def list_conversations(
        self, user_id: UUID, *, include_archived: bool = False, limit: int = 50
    ) -> list[Conversation]:
        stmt = select(ConversationRow).where(ConversationRow.user_id == user_id)
        if not include_archived:
            stmt = stmt.where(ConversationRow.status == "active")
        stmt = stmt.order_by(ConversationRow.updated_at.desc()).limit(limit)
        async with self._db.sessions() as session:
            return [Conversation.model_validate(r) for r in (await session.execute(stmt)).scalars()]

    async def update(
        self,
        user_id: UUID,
        conversation_id: UUID,
        *,
        title: str | None = None,
        archived: bool | None = None,
    ) -> Conversation:
        async with self._db.transaction() as session:
            row = await self._row(session, user_id, conversation_id, for_update=True)
            if title is not None:
                row.title = title
            if archived is not None:
                row.status = "archived" if archived else "active"
            row.updated_at = datetime.now(UTC)
            await session.flush()
            await session.refresh(row)
            return Conversation.model_validate(row)

    async def delete(self, user_id: UUID, conversation_id: UUID) -> None:
        async with self._db.transaction() as session:
            await self._row(session, user_id, conversation_id)
            await session.execute(
                delete(ConversationRow).where(ConversationRow.id == conversation_id)
            )

    async def add_message(
        self,
        session: AsyncSession,
        conversation_id: UUID,
        message: Message,
        *,
        message_id: UUID | None = None,
        run_id: UUID | None = None,
        model: str | None = None,
        stop_reason: str | None = None,
    ) -> StoredMessage:
        """Append within the caller's transaction; bumps the conversation and sets a title
        from the first user message."""
        row = MessageRow(
            id=message_id or new_id(),
            conversation_id=conversation_id,
            run_id=run_id,
            role=message.role,
            parts=[p.model_dump(mode="json") for p in message.parts],
            model=model,
            stop_reason=stop_reason,
        )
        session.add(row)
        await session.execute(
            update(ConversationRow)
            .where(ConversationRow.id == conversation_id)
            .values(updated_at=datetime.now(UTC))
        )
        if message.role == "user":
            await session.execute(
                update(ConversationRow)
                .where(ConversationRow.id == conversation_id, ConversationRow.title.is_(None))
                .values(title=title_from(message.text))
            )
        await session.flush()
        await session.refresh(row)
        return _to_stored(row)

    async def history(
        self,
        user_id: UUID,
        conversation_id: UUID,
        *,
        before: UUID | None = None,
        limit: int = 200,
    ) -> list[StoredMessage]:
        """Newest ``limit`` messages (before ``before``), returned oldest first."""
        async with self._db.sessions() as session:
            await self._row(session, user_id, conversation_id)
            stmt = select(MessageRow).where(MessageRow.conversation_id == conversation_id)
            if before is not None:
                stmt = stmt.where(MessageRow.id < before)
            rows = (
                await session.execute(stmt.order_by(MessageRow.id.desc()).limit(limit))
            ).scalars()
            return [_to_stored(r) for r in reversed(list(rows))]

    async def lock(
        self, session: AsyncSession, user_id: UUID, conversation_id: UUID
    ) -> Conversation:
        """Row-lock the conversation for the rest of the transaction (serialises turns)."""
        return Conversation.model_validate(
            await self._row(session, user_id, conversation_id, for_update=True)
        )

    async def _row(
        self,
        session: AsyncSession,
        user_id: UUID,
        conversation_id: UUID,
        *,
        for_update: bool = False,
    ) -> ConversationRow:
        stmt = select(ConversationRow).where(
            ConversationRow.id == conversation_id, ConversationRow.user_id == user_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise NotFoundError("No such conversation.")
        return row
