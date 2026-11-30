"""Conversations, history and sending messages (a message starts a run)."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from verity.api.auth import CurrentPrincipal
from verity.api.deps import ContainerDep
from verity.api.v1.runs import RunView, run_view
from verity.conversations import Channel, Conversation
from verity.llm import TextPart

router = APIRouter(tags=["conversations"])


class CreateConversation(BaseModel):
    channel: Channel = "api"
    title: str | None = Field(default=None, max_length=200)


class UpdateConversation(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    archived: bool | None = None


class ConversationList(BaseModel):
    items: list[Conversation]


class InputTextPart(BaseModel):
    type: Literal["text"] = "text"
    text: str = Field(min_length=1, max_length=100_000)


class SendOptions(BaseModel):
    model_profile: str | None = None


class SendMessage(BaseModel):
    parts: list[InputTextPart] = Field(min_length=1, max_length=20)
    options: SendOptions = SendOptions()


class ClientPart(BaseModel):
    type: Literal["text"]
    text: str


class MessageView(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    parts: list[ClientPart]
    run_id: UUID | None
    model: str | None
    stop_reason: str | None
    created_at: datetime


class MessageList(BaseModel):
    items: list[MessageView]
    next_before: UUID | None = Field(description="Pass as ?before= for older messages")


class SendResult(BaseModel):
    message: MessageView
    run: RunView


@router.get("/conversations", response_model=ConversationList)
async def list_conversations(
    principal: CurrentPrincipal,
    container: ContainerDep,
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ConversationList:
    items = await container.conversations.list_conversations(
        principal.user.id, include_archived=include_archived, limit=limit
    )
    return ConversationList(items=items)


@router.post("/conversations", response_model=Conversation, status_code=201)
async def create_conversation(
    body: CreateConversation, principal: CurrentPrincipal, container: ContainerDep
) -> Conversation:
    return await container.conversations.create(
        principal.user.id, channel=body.channel, title=body.title
    )


@router.get("/conversations/{conversation_id}", response_model=Conversation)
async def get_conversation(
    conversation_id: UUID, principal: CurrentPrincipal, container: ContainerDep
) -> Conversation:
    return await container.conversations.get(principal.user.id, conversation_id)


@router.patch("/conversations/{conversation_id}", response_model=Conversation)
async def update_conversation(
    conversation_id: UUID,
    body: UpdateConversation,
    principal: CurrentPrincipal,
    container: ContainerDep,
) -> Conversation:
    return await container.conversations.update(
        principal.user.id, conversation_id, title=body.title, archived=body.archived
    )


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: UUID, principal: CurrentPrincipal, container: ContainerDep
) -> Response:
    await container.conversations.delete(principal.user.id, conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _message_view(stored: object) -> MessageView:
    from verity.conversations import StoredMessage

    assert isinstance(stored, StoredMessage)
    return MessageView(
        id=stored.id,
        role=stored.message.role,
        # Provider blocks (model reasoning) stay server-side.
        parts=[
            ClientPart(type="text", text=p.text)
            for p in stored.message.parts
            if isinstance(p, TextPart)
        ],
        run_id=stored.run_id,
        model=stored.model,
        stop_reason=stored.stop_reason,
        created_at=stored.created_at,
    )


@router.get("/conversations/{conversation_id}/messages", response_model=MessageList)
async def list_messages(
    conversation_id: UUID,
    principal: CurrentPrincipal,
    container: ContainerDep,
    before: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> MessageList:
    stored = await container.conversations.history(
        principal.user.id, conversation_id, before=before, limit=limit
    )
    return MessageList(
        items=[_message_view(m) for m in stored],
        next_before=stored[0].id if len(stored) == limit else None,
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=SendResult,
    status_code=status.HTTP_202_ACCEPTED,
)
async def send_message(
    conversation_id: UUID,
    body: SendMessage,
    principal: CurrentPrincipal,
    container: ContainerDep,
) -> SendResult:
    """Store the message and start a run; follow it at ``run.events_url`` (SSE)."""
    started = await container.chat.send(
        principal.user,
        conversation_id,
        tuple(TextPart(text=p.text) for p in body.parts),
        model_profile=body.options.model_profile,
    )
    return SendResult(message=_message_view(started.message), run=run_view(started.run))
