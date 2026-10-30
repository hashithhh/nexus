"""Custom exception hierarchy and FastAPI exception handlers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, cast

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.responses import Response
from structlog.stdlib import BoundLogger

from app.core.logging import get_logger

logger: BoundLogger = get_logger(__name__)


class AppError(Exception):
    """Base application error. Subclass to add domain semantics."""

    status_code: int = status.HTTP_400_BAD_REQUEST
    code: str = "app_error"
    #: Response headers the error needs carried through, e.g. Retry-After on a
    #: 429. Subclasses set this per instance; most errors never need it.
    headers: dict[str, str] | None = None

    def __init__(self, message: str, *, code: str | None = None, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        if code:
            self.code = code


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "conflict"


class AuthenticationError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = "authentication_failed"


class AuthorizationError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "forbidden"


class ValidationError(AppError):
    status_code = 422
    code = "validation_error"


def _error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=jsonable_encoder({"error": {"code": code, "message": message, **extra}}),
        headers=headers,
    )


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    logger.warning(
        "app_error",
        code=exc.code,
        message=exc.message,
        details=exc.details,
        path=str(request.url.path),
    )
    return _error_response(
        exc.status_code,
        exc.code,
        exc.message,
        headers=exc.headers,
        details=exc.details,
    )


def _sanitize_validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    """Reduce validation errors to what a client needs, minus the value.

    ``exc.errors()`` carries the rejected ``input`` (and a ``ctx`` that often
    repeats it), so a refused password would otherwise be echoed back in the
    422 body and written to the logs in plaintext. Keep the location and the
    message; drop everything that could carry the submitted value.
    """
    return [
        {
            "type": error.get("type"),
            "loc": list(error.get("loc", ())),
            "msg": error.get("msg"),
        }
        for error in exc.errors()
    ]


async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = _sanitize_validation_errors(exc)
    logger.warning(
        "validation_error",
        path=str(request.url.path),
        errors=errors,
    )
    return _error_response(
        422,
        "validation_error",
        "Request validation failed",
        errors=errors,
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_exception", path=str(request.url.path))
    return _error_response(
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "internal_error",
        "An unexpected error occurred.",
    )


def register_exception_handlers(app: FastAPI) -> None:
    handler = Callable[[Request, Exception], Response | Awaitable[Response]]
    app.add_exception_handler(AppError, cast(handler, app_error_handler))
    app.add_exception_handler(RequestValidationError, cast(handler, validation_exception_handler))
    app.add_exception_handler(Exception, unhandled_exception_handler)
