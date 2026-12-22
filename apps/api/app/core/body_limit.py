"""Refuse a request body that is too large before the application reads it.

FastAPI parses a form before it runs the login dependency, so without this
anyone could fill the server's disk with one upload.
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.exceptions import error_response

MAX_FILE_BYTES = 16 * 1024 * 1024
# Room for the form fields and boundaries around the file.
MAX_BODY_BYTES = MAX_FILE_BYTES + 64 * 1024


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        refusal = error_response(413, "payload_too_large", "Files can be up to 16 MB.")
        declared = Request(scope).headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            await refusal(scope, receive, send)
            return

        received = 0
        refused = False
        started = False

        async def counted() -> Message:
            nonlocal received, refused
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_BODY_BYTES:
                refused = True
                # The parser stops here. Its own error answer is replaced below.
                return {"type": "http.disconnect"}
            return message

        async def replaced(message: Message) -> None:
            nonlocal started
            if refused and not started:
                return
            started = True
            await send(message)

        try:
            await self.app(scope, counted, replaced)
        except Exception:
            if not refused or started:
                raise
        if refused and not started:
            await refusal(scope, receive, send)
