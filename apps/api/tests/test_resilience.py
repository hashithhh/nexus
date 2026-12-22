"""Exercise real provider adapters with synthetic upstream responses."""

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest

from app.agents.base_agent import AgentLLMCallError, AgentProviderBusy, BaseAgent
from app.agents.breaker import breakers
from app.core.config import get_settings
from app.services.usage import Meter, meter

pytestmark = pytest.mark.asyncio


@pytest.fixture
def agent(monkeypatch):
    breakers.clear()
    monkeypatch.setattr(get_settings(), "llm_provider", "openai")
    yield BaseAgent(name="test", system_prompt="test")
    breakers.clear()


def answer():
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


async def test_retry_is_bounded_and_counts_reported_tokens_only(agent):
    usage = Meter()
    token = meter.set(usage)
    try:
        with patch.object(
            httpx.AsyncClient, "post", side_effect=[httpx.Response(503), answer()]
        ) as call:
            assert await agent._call_llm("q", "test", 0, 10) == "hello"
            assert call.await_count == 2
        assert usage.tokens == 15 and usage.calls == 2
    finally:
        meter.reset(token)


async def test_rate_limit_opens_breaker_then_single_probe(agent):
    with patch.object(httpx.AsyncClient, "post", return_value=httpx.Response(429)) as call:
        for _ in range(4):
            with pytest.raises(AgentProviderBusy):
                await agent._call_llm("q", "test", 0, 10)
        assert call.await_count == 3
    b = breakers["openai"]
    b.until = 1
    assert b.enter() and not b.enter()
    b.passed()
    assert b.enter()


async def test_opt_in_fallback_reports_actual_model(agent, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "fallback_provider", "groq")
    monkeypatch.setattr(settings, "fallback_model", "backup")
    monkeypatch.setattr(settings, "groq_api_key", "fake")
    with patch.object(
        httpx.AsyncClient, "post", side_effect=[httpx.Response(429), answer()]
    ) as call:
        response = await agent.run("q")
        assert response.model_used == "backup"
        assert "groq.com" in call.await_args.args[0]


async def test_deadline_does_not_duplicate_call(agent, monkeypatch):
    async def hang(*args):
        await asyncio.sleep(2)

    monkeypatch.setattr(get_settings(), "provider_deadline_seconds", 0.02)
    with (
        patch.object(agent, "_call_provider", side_effect=hang) as call,
        pytest.raises(AgentLLMCallError, match="deadline"),
    ):
        await agent._call_llm("q", "test", 0, 10)
    assert call.await_count == 1


async def register(client, email):
    result = await client.post(
        "/api/v1/auth/register", json={"email": email, "password": "Strong-Password-32"}
    )
    result.raise_for_status()
    return {"Authorization": "Bearer " + result.json()["access_token"]}


async def test_activity_is_account_scoped(client):
    headers = await register(client, "reader@example.com")
    other = await register(client, "another@example.com")
    payload = {"query": "Explain the process"}
    with patch.object(BaseAgent, "_call_llm", return_value="sample response"):
        for _ in range(2):
            (
                await client.post("/api/v1/agents/query", json=payload, headers=headers)
            ).raise_for_status()
    activity = (await client.get("/api/v1/agents/activity", headers=headers)).json()
    assert activity["turns"] == activity["completed"] == 2
    assert "estimated_usd" not in activity and "daily_limit" not in activity
    assert (await client.get("/api/v1/agents/activity", headers=other)).json()["turns"] == 0


async def test_replay_requires_owner_and_does_not_regenerate(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "attribution_enabled", False)
    headers = await register(client, "resume@example.com")
    other = await register(client, "other@example.com")
    monkeypatch.setattr(get_settings(), "stream_replay_seconds", 60)
    cache = {}

    async def store(ns, key, value, **kwargs):
        cache[(ns, key)] = value

    async def read(ns, key):
        return cache.get((ns, key))

    text = "sample response. " * 12
    with (
        patch("app.core.cache.set_one", store),
        patch("app.core.cache.get", read),
        patch.object(BaseAgent, "_call_llm", return_value=text) as provider,
    ):
        result = await client.post(
            "/api/v1/agents/query/stream", json={"query": "Test replay"}, headers=headers
        )
        calls = provider.await_count
        body = [
            json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")
        ]
        pieces = [e["payload"]["text"] for e in body if e["type"] == "delta"]
        path = "/api/v1/agents/query/stream/" + body[0]["message_id"] + "?after=1"
        assert (await client.get(path, headers=other)).status_code == 404
        replay = await client.get(path, headers=headers)
        replay.raise_for_status()
        events = [
            json.loads(line[6:]) for line in replay.text.splitlines() if line.startswith("data: ")
        ]
        assert events[-1]["type"] == "done"
        assert [e["payload"]["text"] for e in events[:-1]] == pieces[1:]
        assert len(pieces) > 1 and provider.await_count == calls


async def test_local_model_is_pinned_and_does_not_use_hosted_credentials(agent, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "default_llm_model", "local-test")
    with patch.object(httpx.AsyncClient, "post", return_value=answer()) as call:
        result = await agent.run("q")
        assert result.model_used == "local-test"
        assert call.await_args.args[0] == "http://127.0.0.1:11434/v1/chat/completions"
        assert "Authorization" not in call.await_args.kwargs["headers"]


async def test_gateway_provider_sends_the_alias_and_key_to_the_gateway(agent, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "default_llm_model", "default")
    monkeypatch.setattr(settings, "gateway_url", "http://gateway:8080/")
    monkeypatch.setattr(settings, "gateway_api_key", "gw-key")
    with patch.object(httpx.AsyncClient, "post", return_value=answer()) as call:
        result = await agent.run("q")
    assert result.response == "hello"
    assert call.await_args.args[0] == "http://gateway:8080/v1/chat/completions"
    assert call.await_args.kwargs["json"]["model"] == "default"
    assert call.await_args.kwargs["headers"]["Authorization"] == "Bearer gw-key"


async def test_gateway_capacity_refusal_surfaces_as_busy(agent, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "gateway")
    monkeypatch.setattr(settings, "gateway_url", "http://gateway:8080")
    busy = httpx.Response(429, json={"error": {"type": "busy"}})
    with (
        patch.object(httpx.AsyncClient, "post", return_value=busy),
        pytest.raises(AgentProviderBusy),
    ):
        await agent.run("q")
