"""Streaming call to one OpenAI-compatible backend.

The gateway always asks upstream for a stream, even when its own caller wants a
single JSON reply: only a stream shows when the first token arrived, which is
what time-to-first-token and fallback-before-first-token both depend on.
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from gateway.config import BackendConfig


class UpstreamError(Exception):
    """The backend failed. `retryable` errors may fall back to another backend."""

    def __init__(self, message: str, *, status: int = 502, retryable: bool = True) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


async def stream_chat(
    client: httpx.AsyncClient, backend: BackendConfig, body: dict[str, Any]
) -> AsyncGenerator[dict[str, Any], None]:
    """Yield the backend's parsed `chat.completion.chunk` objects in order."""
    payload = {
        **body,
        "model": backend.model,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    headers = {"Authorization": f"Bearer {backend.api_key}"} if backend.api_key else {}
    url = backend.url.rstrip("/") + "/v1/chat/completions"
    try:
        async with client.stream(
            "POST",
            url,
            json=payload,
            headers=headers,
            timeout=httpx.Timeout(backend.request_timeout_seconds, connect=5.0),
        ) as response:
            if response.status_code != 200:
                await response.aread()
                status = response.status_code
                # 4xx other than 408/429 means this request is wrong, and
                # another backend would reject it the same way.
                retryable = status >= 500 or status in (408, 429)
                raise UpstreamError(
                    f"{backend.name} returned {status}", status=status, retryable=retryable
                )
            saw_finish = False
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    chunk = json.loads(data)
                except ValueError as exc:
                    raise UpstreamError(f"{backend.name} sent malformed JSON") from exc
                if isinstance(chunk, dict):
                    if "error" in chunk:
                        raise UpstreamError(f"{backend.name} reported an error mid-stream")
                    if chunk_finish_reason(chunk) is not None:
                        saw_finish = True
                    yield chunk
            if not saw_finish:
                raise UpstreamError(f"{backend.name} stream ended without a completion marker")
    except httpx.HTTPError as exc:
        raise UpstreamError(f"{backend.name} unreachable: {type(exc).__name__}") from exc


def chunk_text(chunk: dict[str, Any]) -> str:
    """The generated text carried by one chunk, or ''."""
    choices = chunk.get("choices") or []
    if not choices:
        return ""
    delta = choices[0].get("delta") or {}
    content = delta.get("content")
    return content if isinstance(content, str) else ""


def chunk_finish_reason(chunk: dict[str, Any]) -> str | None:
    choices = chunk.get("choices") or []
    if not choices:
        return None
    reason = choices[0].get("finish_reason")
    return reason if isinstance(reason, str) else None
