"""Structured logging. Tracing setup lives in ``verity.observability.tracing`` (it depends
on FastAPI instrumentation and is imported only by the composition root)."""

from verity.observability.logging import configure_logging, get_logger

__all__ = ["configure_logging", "get_logger"]
