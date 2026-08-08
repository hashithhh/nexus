"""Baseline security response headers.

These are the headers a browser actually consults, not a full CSP program —
a `script-src`/`style-src` policy has to know every asset origin the frontend
uses and belongs to the app serving the HTML, not this JSON API. What belongs
here is provider-agnostic and safe to apply unconditionally:

* ``Strict-Transport-Security`` — tells the browser to never downgrade this
  origin to plain HTTP again, once it has been seen over HTTPS. Harmless to
  send over HTTP too (browsers ignore HSTS on insecure responses), so it is
  not conditioned on scheme detection here.
* ``X-Content-Type-Options: nosniff`` — stops a browser from executing a
  response as something other than its declared content type.
* ``X-Frame-Options: DENY`` — an API has no UI to clickjack, but costs
  nothing to set and blocks this origin being framed at all.
* ``Referrer-Policy: strict-origin-when-cross-origin`` — avoids leaking full
  request paths (which can carry ids in query strings) to third-party
  Referer headers.
* ``Permissions-Policy`` — an API serves no camera/mic/geolocation; disabling
  them explicitly costs nothing and closes a class of embedding abuse.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response as StarletteResponse

_HEADERS: dict[str, str] = {
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Adds a fixed set of hardening headers to every response."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[StarletteResponse]]
    ) -> StarletteResponse:
        response = await call_next(request)
        for name, value in _HEADERS.items():
            response.headers.setdefault(name, value)
        return response
