"""``verity-worker``: executes runs (ADR-0022). Stops cleanly on SIGTERM/SIGINT; runs in
progress go back to the queue and resume on the next worker from their last step."""

import asyncio
import signal
import sys

from verity import __version__
from verity.config import load_settings
from verity.container import Container
from verity.kernel.errors import ConfigurationError
from verity.observability import configure_logging, get_logger

log = get_logger("verity.worker")


async def _main() -> None:
    settings = load_settings()
    configure_logging(settings.logging)
    container = Container.build(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    worker = container.worker()
    log.info("worker.boot", version=__version__, worker=worker.id)
    try:
        await worker.run(stop)
    finally:
        await container.aclose()


def run() -> None:
    try:
        asyncio.run(_main())
    except ConfigurationError as exc:
        print(exc.detail, file=sys.stderr)
        raise SystemExit(2) from None
