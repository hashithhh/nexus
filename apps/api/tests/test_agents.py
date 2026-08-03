"""Unit and integration tests for the multi-agent system."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.agents.base_agent import AgentConfigurationError, AgentRunResult, BaseAgent
from app.agents.manager import ManagerAgent
from app.agents.router import AgentRouter


def test_router_routing_logic():
    """Verify that AgentRouter routes queries to the correct specialized agents."""
    router = AgentRouter()

    # Coding queries
    assert router.route("Write a python function to check if a number is prime") == "CodingAgent"
    assert router.route("How to debug a segmentation fault in C++?") == "CodingAgent"
    assert router.route("Explain this typescript class structure") == "CodingAgent"

    # Writing queries
    assert (
        router.route("Draft a professional email to my manager asking for time off")
        == "WritingAgent"
    )
    assert router.route("Write a short blog post about productivity tips") == "WritingAgent"
    assert (
        router.route("Can you proofread this paragraph and fix any grammar issues?")
        == "WritingAgent"
    )

    # Research queries
    assert router.route("Summarize the history of quantum computing") == "ResearchAgent"
    assert router.route("What are the key facts about the Treaty of Versailles?") == "ResearchAgent"
    assert (
        router.route("Analyze the economic impact of clean energy investments") == "ResearchAgent"
    )

    # Fallback default query
    assert router.route("Hello, how are you today?") == "ResearchAgent"

    # Phase 2 validation queries
    assert router.route("Write Python binary search.") == "CodingAgent"
    assert router.route("Explain quantum computing.") == "ResearchAgent"
    assert router.route("Write a blog about AI.") == "WritingAgent"


@pytest.mark.asyncio
async def test_manager_delegation():
    """Verify that ManagerAgent correctly routes and calls execution on the correct agent."""
    manager = ManagerAgent()

    with patch.object(BaseAgent, "run", new_callable=AsyncMock) as mock_run:
        mock_run.return_value = AgentRunResult(
            agent_name="CodingAgent",
            response="Mocked Response",
            model_used="gpt-4o-mini",
        )

        # Coding query
        res = await manager.process_query("How to code quicksort in Python?")
        assert res["agent_name"] == "CodingAgent"
        assert res["response"] == "Mocked Response"
        assert res["model_used"] == "gpt-4o-mini"
        mock_run.assert_called_once_with(
            query="How to code quicksort in Python?",
            model=None,
            temperature=None,
            max_tokens=None,
            db=None,
            user_id=None,
            history=None,
            emit=None,
            workspace_ids=None,
        )

        mock_run.reset_mock()
        mock_run.return_value = AgentRunResult(
            agent_name="WritingAgent",
            response="Mocked Response",
            model_used="gpt-4o-mini",
        )

        # Writing query
        res = await manager.process_query("Write a poem about rain")
        assert res["agent_name"] == "WritingAgent"
        assert res["response"] == "Mocked Response"
        mock_run.assert_called_once_with(
            query="Write a poem about rain",
            model=None,
            temperature=None,
            max_tokens=None,
            db=None,
            user_id=None,
            history=None,
            emit=None,
            workspace_ids=None,
        )


@pytest.mark.asyncio
async def test_base_agent_missing_config():
    """Verify that BaseAgent raises AgentConfigurationError when API keys are missing."""
    agent = BaseAgent(name="TestAgent", system_prompt="System Prompt")

    # Force empty settings for testing
    with patch("app.agents.base_agent.get_settings") as mock_settings:
        s = mock_settings.return_value
        s.llm_provider = None
        s.openai_api_key = None
        s.anthropic_api_key = None
        s.groq_api_key = None
        s.together_api_key = None
        s.default_llm_model = "gpt-4o-mini"

        with pytest.raises(AgentConfigurationError) as exc_info:
            await agent.execute("Hello")
        assert "OpenAI API key is missing" in str(exc_info.value)


class _Settings:
    """Minimal settings stand-in for provider-resolution tests."""

    def __init__(self, **kw):
        self.llm_provider = kw.get("llm_provider")
        self.openai_api_key = kw.get("openai_api_key")
        self.anthropic_api_key = kw.get("anthropic_api_key")
        self.groq_api_key = kw.get("groq_api_key")
        self.together_api_key = kw.get("together_api_key")


def test_resolve_provider_infers_groq_from_single_key():
    """A Groq-only deployment running a bare llama model routes to Groq —
    the model name has no 'groq' tag, so this exercises key inference."""
    from app.agents.base_agent import resolve_llm_provider

    settings = _Settings(groq_api_key="gsk_test")
    assert resolve_llm_provider("llama-3.3-70b-versatile", settings) == "groq"


def test_resolve_provider_honors_model_hints():
    from app.agents.base_agent import resolve_llm_provider

    # Model-name hints win even when multiple keys are configured.
    both = _Settings(openai_api_key="sk", anthropic_api_key="sk", groq_api_key="gsk")
    assert resolve_llm_provider("claude-3-5-sonnet-20241022", both) == "anthropic"
    assert resolve_llm_provider("gpt-4o-mini", both) == "openai"
    assert resolve_llm_provider("llama-3.1-8b-instant", _Settings(groq_api_key="g")) == "groq"


def test_resolve_provider_explicit_override_wins():
    from app.agents.base_agent import resolve_llm_provider

    # Explicit LLM_PROVIDER beats the model-name hint.
    settings = _Settings(llm_provider="groq", groq_api_key="gsk", openai_api_key="sk")
    assert resolve_llm_provider("gpt-4o-mini", settings) == "groq"


@pytest.mark.asyncio
async def test_agents_api_endpoint(client):
    """Verify that the /agents/query endpoint works properly with auth and returns valid JSON."""
    # First, register to get a valid authentication token
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "agent.tester@example.com",
            "password": "SuperSecret-123",
            "full_name": "Agent Tester",
        },
    )
    assert reg.status_code == 201, reg.text
    token = reg.json()["access_token"]

    headers = {"Authorization": f"Bearer {token}"}

    # Test request
    payload = {
        "query": "Write a python script to download files",
        "model": "gpt-4o",
        "temperature": 0.5,
    }

    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_call_llm:
        mock_call_llm.return_value = "import urllib.request\n..."

        response = await client.post(
            "/api/v1/agents/query",
            json=payload,
            headers=headers,
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["agent_name"] == "CodingAgent"
        assert "import urllib.request" in body["response"]
        assert body["model_used"] == "gpt-4o"


@pytest.mark.asyncio
async def test_agents_api_unauthorized(client):
    """Verify that calling the query endpoint without auth returns 401."""
    payload = {"query": "Tell me a joke"}
    response = await client.post("/api/v1/agents/query", json=payload)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_agents_api_stream_endpoint(client):
    """The SSE endpoint emits meta, delta, and done events in order."""
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "stream.tester@example.com",
            "password": "SuperSecret-123",
            "full_name": "Stream Tester",
        },
    )
    assert reg.status_code == 201, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    payload = {
        "query": "Write a python script to download files",
        "history": [
            {"role": "user", "content": "I code in python"},
            {"role": "assistant", "content": "Noted."},
        ],
    }

    with patch.object(BaseAgent, "_call_llm", new_callable=AsyncMock) as mock_call_llm:
        mock_call_llm.return_value = "import urllib.request\n" + "x" * 100

        response = await client.post(
            "/api/v1/agents/query/stream",
            json=payload,
            headers=headers,
        )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text

    # SSE v2: chronological pipeline events, then deltas, then done.
    reasoning_pos = body.find("event: reasoning")
    agent_start_pos = body.find("event: agent_start")
    delta_pos = body.find("event: delta")
    done_pos = body.find("event: done")
    assert -1 < reasoning_pos < agent_start_pos < delta_pos < done_pos
    # The real retrieval stage is surfaced as a tool call.
    assert body.find("event: tool_call") < delta_pos
    assert '"tool": "hybrid_retrieval"' in body
    assert '"agent_name": "CodingAgent"' in body
    assert "import urllib.request" in body
    # Long responses are split into multiple delta chunks.
    assert body.count("event: delta") > 1

    # Every event carries the v2 envelope.
    import json as _json

    first_data = body.split("data: ", 1)[1].split("\n", 1)[0]
    envelope = _json.loads(first_data)
    assert set(envelope) == {"type", "timestamp", "session_id", "message_id", "payload"}
