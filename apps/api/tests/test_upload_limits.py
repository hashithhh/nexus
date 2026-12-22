"""Uploads are bounded before anyone is authenticated and before parsing."""

from __future__ import annotations

import uuid

import pytest

from app.core.body_limit import MAX_FILE_BYTES
from app.core.exceptions import ValidationError
from app.rag.ingestion import extractors
from app.rag.ingestion.extractors import DocumentTextExtractor

TOO_LARGE = MAX_FILE_BYTES + 2 * 1024 * 1024


@pytest.mark.parametrize("path", ["/api/v1/documents/upload", "/api/v1/jobs/ingest"])
async def test_a_declared_oversized_upload_is_refused_before_login(client, path) -> None:
    response = await client.post(path, files={"file": ("big.txt", b"a" * TOO_LARGE, "text/plain")})
    assert response.status_code == 413
    assert response.json()["error"]["message"] == "Files can be up to 16 MB."


async def test_an_upload_that_hides_its_size_is_stopped_while_it_streams(client) -> None:
    sent = 0

    async def body():
        nonlocal sent
        yield b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n'
        while sent < 4 * MAX_FILE_BYTES:
            sent += 1024 * 1024
            yield b"a" * (1024 * 1024)
        yield b"\r\n--x--\r\n"

    response = await client.post(
        "/api/v1/documents/upload",
        content=body(),
        headers={"content-type": "multipart/form-data; boundary=x"},
    )
    assert response.status_code == 413


async def test_an_ordinary_upload_still_reaches_the_login_check(client) -> None:
    response = await client.post(
        "/api/v1/jobs/ingest",
        files={"file": ("a.txt", b"hello", "text/plain")},
        headers={"idempotency-key": str(uuid.uuid4())},
    )
    assert response.status_code == 401


def test_every_upload_route_gets_the_same_text_checks(monkeypatch) -> None:
    with pytest.raises(ValidationError, match="No readable text found"):
        DocumentTextExtractor().extract("empty.txt", b"  \n ")
    monkeypatch.setattr(extractors, "MAX_TEXT_CHARS", 10)
    with pytest.raises(ValidationError, match="too much text"):
        DocumentTextExtractor().extract("long.txt", b"eleven chars")


async def test_the_web_app_can_tell_that_there_is_no_queue(client) -> None:
    account = {"email": "queue@example.com", "password": "SuperSecret-123"}
    token = (await client.post("/api/v1/auth/register", json=account)).json()["access_token"]
    response = await client.post(
        "/api/v1/jobs/ingest",
        files={"file": ("a.txt", b"hello", "text/plain")},
        headers={"idempotency-key": str(uuid.uuid4()), "authorization": f"Bearer {token}"},
    )
    assert response.json()["error"]["code"] == "queue_unavailable"
