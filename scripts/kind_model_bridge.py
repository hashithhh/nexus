"""Expose only the two inference routes on the private kind Docker network."""

import os

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

app = FastAPI(openapi_url=None)
transport = httpx.AsyncHTTPTransport(uds="/model/ollama.sock")
client = httpx.AsyncClient(transport=transport, base_url="http://localhost", timeout=120)


@app.get("/healthz")
@app.get("/api/tags")
async def models():
    response = await client.get("/api/tags")
    response.raise_for_status()
    available = [m["name"] for m in response.json()["models"]]
    if os.environ["MODEL"] not in available:
        raise HTTPException(503, "Configured model is not installed")
    return {"models": [{"name": os.environ["MODEL"]}]}


@app.post("/v1/chat/completions")
async def complete(request: Request):
    payload = await request.json()
    if payload.get("model") != os.environ["MODEL"]:
        raise HTTPException(404, "Unknown model")
    upstream = client.build_request("POST", "/v1/chat/completions", json=payload)
    response = await client.send(upstream, stream=True)
    return StreamingResponse(
        response.aiter_bytes(),
        status_code=response.status_code,
        media_type=response.headers.get("content-type"),
        background=BackgroundTask(response.aclose),
    )
