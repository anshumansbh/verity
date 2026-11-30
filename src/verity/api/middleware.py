"""Request context: request id, structured access log, contextvars binding."""

import re
import time

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from verity.kernel.ids import new_id
from verity.observability import get_logger

REQUEST_ID_HEADER = "x-request-id"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_QUIET_PATHS = frozenset({"/health/live"})

log = get_logger("verity.http")


class RequestContextMiddleware:
    """Pure ASGI middleware (works with streaming responses, unlike BaseHTTPMiddleware)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = dict(scope.get("headers") or []).get(REQUEST_ID_HEADER.encode(), b"")
        candidate = incoming.decode("latin-1")
        request_id = candidate if _VALID_REQUEST_ID.match(candidate) else new_id().hex
        scope.setdefault("state", {})["request_id"] = request_id

        status_code = 500
        start = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                headers = list(message.get("headers", []))
                headers.append((REQUEST_ID_HEADER.encode(), request_id.encode()))
                message["headers"] = headers
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            try:
                await self.app(scope, receive, send_wrapper)
            finally:
                if scope["path"] not in _QUIET_PATHS:
                    log.info(
                        "http.request",
                        method=scope["method"],
                        path=scope["path"],
                        status=status_code,
                        duration_ms=round((time.perf_counter() - start) * 1000, 1),
                    )
