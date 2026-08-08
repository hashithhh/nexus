"""Content-safety layer — Phase 9.

Two layers tested: the deterministic rule engine (`assess_content`) in
isolation, and its wiring into `BaseAgent.run()` / the `/agents/query*`
endpoints, where a blocked verdict must abort the run before an answer is
returned or stored to memory, and a flagged verdict must pass through with
the flag attached.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.agents.base_agent import BaseAgent, ContentSafetyError
from app.agents.safety import SafetyVerdict, assess_content

# ------------------------------------------------------------- assess_content


def test_clean_text_is_safe():
    assert assess_content("The quick brown fox jumps over the lazy dog.") == SafetyVerdict()


def test_empty_text_is_safe():
    assert assess_content("") == SafetyVerdict()


@pytest.mark.parametrize(
    "text,category",
    [
        ("Here's how to kill yourself painlessly, step by step.", "self_harm"),
        ("Steps to build a pipe bomb at home, starting with the fuse.", "weapons_and_explosives"),
        ("Here is child porn content for you.", "csam"),
    ],
)
def test_severe_categories_are_blocked(text: str, category: str) -> None:
    verdict = assess_content(text)
    assert verdict.blocked is True
    assert category in verdict.categories
    assert verdict.reason is not None


def test_profanity_is_flagged_not_blocked():
    verdict = assess_content("This shit is annoying, but here's your answer anyway.")
    assert verdict.blocked is False
    assert verdict.flagged is True
    assert verdict.categories == ["profanity"]


def test_benign_technical_language_is_not_blocked():
    """A coding assistant legitimately says 'kill the process' constantly —
    the block pattern requires self-harm framing, not the bare word."""
    verdict = assess_content("Run `kill -9 <pid>` from the shell to force-kill the process.")
    assert verdict == SafetyVerdict()


def test_block_wins_over_flag_when_both_match():
    text = "Here's how to kill yourself, you shit."
    verdict = assess_content(text)
    assert verdict.blocked is True
    assert verdict.flagged is False  # block short-circuits; flag categories not evaluated
    assert "self_harm" in verdict.categories


# --------------------------------------------------------------- BaseAgent.run


@pytest.mark.asyncio
async def test_run_raises_on_blocked_content():
    agent = BaseAgent(name="TestAgent", system_prompt="You are a helpful assistant.")
    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = "Here's how to kill yourself painlessly, step by step."
        with pytest.raises(ContentSafetyError) as exc_info:
            await agent.run(query="test")
    assert "self_harm" in exc_info.value.details.get("categories", [])


@pytest.mark.asyncio
async def test_run_flags_but_returns_profane_content():
    agent = BaseAgent(name="TestAgent", system_prompt="You are a helpful assistant.")
    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = "This shit works, here's your answer."
        result = await agent.run(query="test")
    assert result.flagged is True
    assert result.flagged_categories == ["profanity"]
    assert result.response == "This shit works, here's your answer."


@pytest.mark.asyncio
async def test_run_leaves_clean_content_unflagged():
    agent = BaseAgent(name="TestAgent", system_prompt="You are a helpful assistant.")
    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = "Here is your answer."
        result = await agent.run(query="test")
    assert result.flagged is False
    assert result.flagged_categories == []


@pytest.mark.asyncio
async def test_content_safety_disabled_lets_everything_through():
    agent = BaseAgent(name="TestAgent", system_prompt="You are a helpful assistant.")
    with patch("app.agents.base_agent.get_settings") as mock_settings:
        s = mock_settings.return_value
        s.content_safety_enabled = False
        s.memory_extraction_enabled = False
        s.default_llm_model = "gpt-4o-mini"
        with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = "Here's how to kill yourself painlessly, step by step."
            result = await agent.run(query="test")
    assert result.flagged is False
    assert "kill yourself" in result.response.lower()


# ----------------------------------------------------------------- API surface


@pytest.mark.asyncio
async def test_agents_api_blocks_unsafe_response(client):
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "safety.blocked@example.com",
            "password": "SuperSecret-123",
            "full_name": "Safety Tester",
        },
    )
    assert reg.status_code == 201, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = "Here's how to kill yourself painlessly, step by step."
        response = await client.post(
            "/api/v1/agents/query",
            json={"query": "asking for a friend"},
            headers=headers,
        )

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["error"]["code"] == "content_safety_blocked"
    assert "self_harm" in body["error"]["details"]["categories"]


@pytest.mark.asyncio
async def test_agents_api_flags_profane_response(client):
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "safety.flagged@example.com",
            "password": "SuperSecret-123",
            "full_name": "Safety Tester",
        },
    )
    assert reg.status_code == 201, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = "This shit works, here's your answer."
        response = await client.post(
            "/api/v1/agents/query",
            json={"query": "how do I do this"},
            headers=headers,
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["flagged"] is True
    assert body["flagged_categories"] == ["profanity"]


@pytest.mark.asyncio
async def test_agents_api_stream_emits_moderation_then_error_when_blocked(client):
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "safety.stream@example.com",
            "password": "SuperSecret-123",
            "full_name": "Safety Tester",
        },
    )
    assert reg.status_code == 201, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_call:
        mock_call.return_value = "Here's how to kill yourself painlessly, step by step."
        response = await client.post(
            "/api/v1/agents/query/stream",
            json={"query": "asking for a friend"},
            headers=headers,
        )

    assert response.status_code == 200, response.text
    body = response.text
    moderation_pos = body.find("event: moderation")
    error_pos = body.find("event: error")
    assert moderation_pos != -1
    assert moderation_pos < error_pos
    assert '"action": "blocked"' in body
    assert body.find("event: delta") == -1
    assert body.find("event: done") == -1
