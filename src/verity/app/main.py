"""FastAPI application factory and server entry point."""

import asyncio
import contextlib
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from uuid import UUID

import uvicorn
from fastapi import FastAPI

from verity import __version__
from verity.api import health, v1
from verity.api.middleware import RequestContextMiddleware
from verity.api.problems import install_problem_handlers
from verity.config import Environment, Settings, load_settings
from verity.container import Container
from verity.db import listen
from verity.execution import EVENTS_CHANNEL
from verity.kernel.errors import ConfigurationError
from verity.observability import configure_logging, get_logger

log = get_logger("verity.app")


def create_app(settings: Settings | None = None, *, container: Container | None = None) -> FastAPI:
    """``container`` lets tests substitute services (e.g. a scripted model provider)."""
    settings = container.settings if container is not None else (settings or load_settings())
    configure_logging(settings.logging)
    container = container or Container.build(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        log.info("app.started", version=__version__, environment=settings.environment.value)
        stop = asyncio.Event()
        tasks = [
            # Run events written by workers in other processes wake SSE readers here.
            asyncio.create_task(listen(container.db, {EVENTS_CHANNEL: _wake(container)}, stop))
        ]
        if settings.events.relay_enabled:
            tasks.append(
                asyncio.create_task(container.relay.run(stop, settings.events.relay_interval_s))
            )
        if settings.execution.embedded_worker:
            tasks.append(asyncio.create_task(container.worker().run(stop)))
        try:
            yield
        finally:
            stop.set()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await container.aclose()
            log.info("app.stopped")

    expose_docs = settings.environment != Environment.PRODUCTION
    app = FastAPI(
        title="Verity",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if expose_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if expose_docs else None,
    )
    app.state.container = container
    install_problem_handlers(app)
    app.include_router(health.router)
    app.include_router(v1.router)
    app.add_middleware(RequestContextMiddleware)
    container.telemetry.instrument(app, container.db.engine)
    return app


def _wake(container: Container) -> Callable[[str], None]:
    def wake(payload: str) -> None:
        with contextlib.suppress(ValueError):
            container.runs.hub.notify(UUID(payload))

    return wake


def run() -> None:
    """Console entry point: ``verity-api``. Fails fast on invalid configuration."""
    try:
        settings = load_settings()
    except ConfigurationError as exc:
        print(exc.detail, file=sys.stderr)
        raise SystemExit(2) from None
    uvicorn.run(
        lambda: create_app(settings),
        factory=True,
        host=settings.server.host,
        port=settings.server.port,
        log_config=None,
        proxy_headers=True,
        forwarded_allow_ips=settings.server.forwarded_allow_ips,
    )
