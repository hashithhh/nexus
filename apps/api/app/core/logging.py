"""Structured logging via structlog.

Produces JSON logs in production and pretty console logs in development. A
`request_id` is bound to each request by the middleware so every log line for a
given request can be correlated.
"""

from __future__ import annotations

import logging
import sys
from types import TracebackType
from typing import Any, cast

import structlog
from structlog.types import EventDict, Processor

from app.core.config import get_settings


def _add_app_context(_logger: Any, _method: str, event_dict: EventDict) -> EventDict:
    event_dict.setdefault("app", "research-api")
    return event_dict


def configure_logging() -> None:
    """Configure root logging and structlog. Safe to call multiple times."""
    settings = get_settings()
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    is_prod = settings.is_prod

    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _add_app_context,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if is_prod:
        renderer: Processor = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=[*shared_processors, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )

    # Route stdlib logging through structlog too, so uvicorn logs are uniform.
    logging.basicConfig(
        level=level,
        format="%(message)s",
        stream=sys.stderr,
        force=True,
    )
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "sqlalchemy.engine"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Return a bound logger. Use `get_logger(__name__)`."""
    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(name))


def bind_request_context(request_id: str, **extras: Any) -> None:
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id, **extras)


def log_exception(
    logger: structlog.stdlib.BoundLogger,
    exc: BaseException,
    *,
    exc_type: type[BaseException] | None = None,
    exc_value: BaseException | None = None,
    traceback: TracebackType | None = None,
    **context: Any,
) -> None:
    """Helper to log an exception with structured context."""
    logger.error(
        "unhandled_exception",
        error=str(exc),
        error_type=type(exc).__name__,
        **context,
    )
