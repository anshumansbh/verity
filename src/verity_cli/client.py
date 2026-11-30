"""Thin HTTP client for the Verity API, including Server-Sent Events parsing."""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


@dataclass
class SseEvent:
    id: int | None
    type: str
    data: dict[str, Any] = field(default_factory=dict)


def parse_sse(lines: Iterator[str]) -> Iterator[SseEvent]:
    event_id: int | None = None
    event_type = "message"
    data: list[str] = []
    for line in lines:
        if line == "":
            if data:
                yield SseEvent(event_id, event_type, json.loads("\n".join(data)))
            event_id, event_type, data = None, "message", []
            continue
        if line.startswith(":"):
            continue  # comment / keepalive
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "id":
            event_id = int(value)
        elif name == "event":
            event_type = value
        elif name == "data":
            data.append(value)


def _raise_for_problem(response: httpx.Response) -> None:
    if response.is_success:
        return
    try:
        body = response.json()
        raise ApiError(
            response.status_code,
            body.get("code", "error"),
            body.get("detail") or body.get("title", "Request failed"),
        )
    except (ValueError, AttributeError):
        raise ApiError(response.status_code, "http_error", response.text[:200]) from None


class VerityClient:
    def __init__(
        self, server: str, token: str | None, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        headers = {"User-Agent": "verity-cli/0.1"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(
            base_url=server.rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(30.0, read=None),
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._http.request(method, path, **kwargs)
        _raise_for_problem(response)
        return None if response.status_code == 204 else response.json()

    def events(self, run_id: str, after: int = 0) -> Iterator[SseEvent]:
        headers = {"Accept": "text/event-stream"}
        if after:
            headers["Last-Event-ID"] = str(after)
        with self._http.stream("GET", f"/v1/runs/{run_id}/events", headers=headers) as response:
            if not response.is_success:
                response.read()
                _raise_for_problem(response)
            yield from parse_sse(response.iter_lines())
