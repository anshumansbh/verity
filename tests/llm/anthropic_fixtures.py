"""Anthropic Messages API wire fixtures for contract tests.

Hand-written from the documented streaming format (event names and payload shapes of
the Messages API, anthropic-version 2026-10-21). They are not captured traffic; the
opt-in live tests (tests/live) check the same assertions against the real API.
"""

import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx2

Handler = Callable[[httpx2.Request], httpx2.Response]


def sse(*events: dict[str, Any]) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def message_start(
    model: str = "claude-haiku-5-5", input_tokens: int = 25, **usage: int
) -> dict[str, Any]:
    return {
        "type": "message_start",
        "message": {
            "id": "msg_01",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": 1,
                "cache_read_input_tokens": usage.get("cache_read", 0),
                "cache_creation_input_tokens": usage.get("cache_write", 0),
            },
        },
    }


def text_block(index: int, *chunks: str) -> list[dict[str, Any]]:
    return [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "text", "text": ""},
        },
        *(
            {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "text_delta", "text": c},
            }
            for c in chunks
        ),
        {"type": "content_block_stop", "index": index},
    ]


def thinking_block(index: int, signature: str = "sig-abc") -> list[dict[str, Any]]:
    return [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "thinking", "thinking": "", "signature": ""},
        },
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "signature_delta", "signature": signature},
        },
        {"type": "content_block_stop", "index": index},
    ]


def tool_use_block(
    index: int, tool_id: str, name: str, arguments: dict[str, Any]
) -> list[dict[str, Any]]:
    payload = json.dumps(arguments)
    return [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "tool_use", "id": tool_id, "name": name, "input": {}},
        },
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "input_json_delta", "partial_json": payload[:5]},
        },
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "input_json_delta", "partial_json": payload[5:]},
        },
        {"type": "content_block_stop", "index": index},
    ]


def message_end(
    stop_reason: str = "end_turn",
    output_tokens: int = 12,
    stop_details: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    delta: dict[str, Any] = {"stop_reason": stop_reason, "stop_sequence": None}
    if stop_details is not None:
        delta["stop_details"] = stop_details
    return [
        {"type": "message_delta", "delta": delta, "usage": {"output_tokens": output_tokens}},
        {"type": "message_stop"},
    ]


def stream_response(
    *blocks: list[dict[str, Any]],
    start: dict[str, Any] | None = None,
    end: list[dict[str, Any]] | None = None,
) -> httpx2.Response:
    events = [start or message_start()]
    for block in blocks:
        events.extend(block)
    events.extend(end or message_end())
    return httpx2.Response(
        200,
        headers={"content-type": "text/event-stream", "request-id": "req_test_1"},
        content=sse(*events),
    )


def error_response(status: int, error_type: str, message: str = "boom") -> httpx2.Response:
    return httpx2.Response(
        status,
        headers={"content-type": "application/json", "request-id": "req_err_1"},
        json={"type": "error", "error": {"type": error_type, "message": message}},
    )


class Recorder:
    """A MockTransport handler that records request bodies and replays responses."""

    def __init__(
        self, *responses: httpx2.Response | Callable[[dict[str, Any]], httpx2.Response]
    ) -> None:
        self._responses = list(responses)
        self.bodies: list[dict[str, Any]] = []
        self.headers: list[httpx2.Headers] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        self.headers.append(request.headers)
        response = self._responses.pop(0)
        return response(body) if callable(response) else response

    def client(self) -> anthropic.DefaultAsyncHttpxClient:
        return anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(self))
