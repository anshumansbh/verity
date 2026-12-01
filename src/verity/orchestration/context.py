"""Builds the model request for a chat turn: system prompt + as much recent history as
fits the token budget.

History is replayed as text only. Provider blocks (thinking) of earlier turns are
stripped deterministically: the window slides as the conversation grows, and replaying
thinking blocks after their prefix changed is rejected by current models. Turns with no
text (a run that failed before answering) are skipped.
"""

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from verity.llm import ChatRequest, Message, TextPart
from verity.llm.types import ImagePart, Part
from verity.llm.untrusted import UNTRUSTED_NOTICE

CHARS_PER_TOKEN = 3.0  # conservative for English with current Claude tokenizers


def estimate_tokens(message: Message) -> int:
    chars = sum(len(p.text) for p in message.parts if isinstance(p, TextPart))
    images = sum(1 for p in message.parts if isinstance(p, ImagePart))
    return int(chars / CHARS_PER_TOKEN) + 1600 * images + 4


def _replayable(message: Message) -> Message | None:
    parts: tuple[Part, ...] = tuple(
        p
        for p in message.parts
        if isinstance(p, TextPart | ImagePart) and (not isinstance(p, TextPart) or p.text)
    )
    return Message(role=message.role, parts=parts) if parts else None


def select_history(history: list[Message], budget_tokens: int) -> list[Message]:
    """Newest messages that fit ``budget_tokens``, oldest first, starting with a user turn.
    The newest message is always included."""
    kept: list[Message] = []
    used = 0
    for message in reversed(history):
        replay = _replayable(message)
        if replay is None:
            continue
        cost = estimate_tokens(replay)
        if kept and used + cost > budget_tokens:
            break
        kept.append(replay)
        used += cost
    kept.reverse()
    while kept and kept[0].role != "user":
        kept.pop(0)
    return kept


def system_prompt(*, agent_name: str, owner_name: str, timezone: str, now: datetime) -> str:
    try:
        local = now.astimezone(ZoneInfo(timezone))
    except ZoneInfoNotFoundError:
        local, timezone = now, "UTC"
    # Day granularity only: the system prompt stays byte-identical all day (prompt cache).
    return (
        f"You are {agent_name}, the personal AI assistant of {owner_name}.\n"
        f"Today is {local:%A, %d %B %Y} (time zone {timezone}).\n"
        "Answer directly and concisely; use Markdown only when it helps.\n"
        "Use the tools you are given when they help (exact arithmetic, the current time). "
        "Some actions need the owner's approval; if one is declined or fails, say so and "
        "don't retry it in another way. You cannot browse the web, read or send email, or "
        "access files or calendars unless a tool for it is listed; never pretend to.\n"
        f"{UNTRUSTED_NOTICE}"
    )


def build_chat_request(
    *,
    system: str,
    history: list[Message],
    budget_tokens: int,
    max_tokens: int,
) -> ChatRequest:
    return ChatRequest(
        system=(TextPart(text=system),),
        messages=tuple(select_history(history, budget_tokens)),
        max_tokens=max_tokens,
        cache=True,
    )
