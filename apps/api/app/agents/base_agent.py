"""Base agent module.

Provides the foundational BaseAgent class that coordinates system prompts,
model parameters, HTTP requests to LLM providers, and error handling.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.safety import SafetyVerdict, assess_content
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.memory.pipeline import MemoryPipeline

logger = get_logger(__name__)

# Optional SSE v2 event sink: (event_name, payload) -> awaitable.
EmitFn = Callable[[str, dict[str, Any]], Awaitable[None]]


class AgentConfigurationError(AppError):
    """Raised when agent settings or API keys are missing or invalid."""

    status_code = 400
    code = "agent_configuration_error"


class AgentLLMCallError(AppError):
    """Raised when the LLM provider API call fails or returns an error status."""

    status_code = 502
    code = "agent_llm_call_error"


class ContentSafetyError(AppError):
    """Raised when a generated response fails the content-safety check.

    422 (not 500): the request itself was well-formed, but the *answer* it
    would have produced was withheld — the same class of "your input was
    fine, the outcome wasn't" as a validation error.
    """

    status_code = 422
    code = "content_safety_blocked"


_OPENAI_COMPATIBLE_ENDPOINTS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "together": "https://api.together.xyz/v1/chat/completions",
}

_PROVIDER_DISPLAY_NAMES = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "groq": "Groq",
    "together": "Together",
}

# Substrings that pin a model to a provider, regardless of key configuration.
_MODEL_PROVIDER_HINTS = (
    ("claude", "anthropic"),
    ("groq", "groq"),
    ("together", "together"),
    ("gpt", "openai"),
    ("o1-", "openai"),
    ("o3-", "openai"),
    ("davinci", "openai"),
)


def resolve_llm_provider(model: str, settings) -> str:
    """Decide which provider serves ``model``.

    Resolution order, most explicit first:

    1. ``settings.llm_provider`` when set (an operator override).
    2. A recognizable model-name hint (``claude`` → anthropic, ``gpt`` →
       openai, an explicit ``groq``/``together`` tag, …).
    3. The single configured API key — so a Groq-only deployment running
       ``llama-3.3-70b-versatile`` (no provider tag in the name) routes to
       Groq instead of falling through to OpenAI.
    4. OpenAI as the final default.
    """
    explicit = (settings.llm_provider or "").strip().lower()
    if explicit:
        return explicit

    lowered = model.lower()
    for hint, provider in _MODEL_PROVIDER_HINTS:
        if hint in lowered:
            return provider

    configured = [
        name
        for name, key in (
            ("openai", settings.openai_api_key),
            ("anthropic", settings.anthropic_api_key),
            ("groq", settings.groq_api_key),
            ("together", settings.together_api_key),
        )
        if key
    ]
    if len(configured) == 1:
        return configured[0]

    return "openai"


class AgentRunResult(BaseModel):
    """Normalized result returned by every agent execution."""

    agent_name: str = Field(..., description="Agent that produced the response.")
    response: str = Field(..., description="Generated assistant response.")
    model_used: str = Field(..., description="Resolved LLM model used for execution.")
    # Content safety (Phase 9): a blocked response never reaches here — see
    # ContentSafetyError — so these describe only the "allowed through with a
    # caveat" case.
    flagged: bool = Field(False, description="Whether the response tripped a safety flag.")
    flagged_categories: list[str] = Field(
        default_factory=list, description="Safety categories that were flagged, if any."
    )


class BaseAgent:
    """Foundational agent with prompt rendering, async LLM request handling, and error handling."""

    def __init__(
        self,
        name: str,
        system_prompt: str,
        default_model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
    ) -> None:
        self.name = name
        self.system_prompt = system_prompt
        self._default_model = default_model
        self.temperature = temperature
        self.max_tokens = max_tokens
        # Total tokens for the most recent completion (agents are
        # per-request instances, so this never crosses requests).
        self.last_usage: int | None = None
        # Content-safety verdict for the most recent completion; see
        # ContentSafetyError for the blocked case, which raises instead.
        self.last_safety: SafetyVerdict = SafetyVerdict()

    def get_model(self, override_model: str | None = None) -> str:
        """Determine which model to use, falling back to application defaults."""
        settings = get_settings()
        return override_model or self._default_model or settings.default_llm_model

    async def run(
        self,
        query: str,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        db: AsyncSession | None = None,
        user_id: uuid.UUID | None = None,
        memory_pipeline: MemoryPipeline | None = None,
        history: list[dict[str, str]] | None = None,
        emit: EmitFn | None = None,
        workspace_ids: list[uuid.UUID] | None = None,
    ) -> AgentRunResult:
        """Run the agent's query against the LLM, managing configurations and failures.

        When a DB session (or pipeline) is provided, the full RAG flow runs:
        retrieve → rank → fuse → inject before generation, and the exchange is
        processed back into memory afterwards. When ``emit`` is provided, SSE
        v2 events are published at each real pipeline stage.
        """
        selected_model = self.get_model(model)
        temp = temperature if temperature is not None else self.temperature
        tokens = max_tokens if max_tokens is not None else self.max_tokens
        self.last_usage = None

        async def agent_llm_caller(prompt: str) -> str:
            return await self._call_llm(
                query=prompt,
                model=selected_model,
                temperature=temp,
                max_tokens=tokens,
            )

        pipeline: MemoryPipeline | None = None
        if memory_pipeline is not None:
            pipeline = memory_pipeline
            pipeline.llm_caller = agent_llm_caller
        elif db is not None:
            pipeline = MemoryPipeline(db, llm_caller=agent_llm_caller)

        llm_query = query
        if pipeline is not None:
            llm_query = await self._retrieve_context(
                pipeline, query, user_id, history, emit, workspace_ids
            )

        logger.info(
            "agent_execution_start",
            agent=self.name,
            model=selected_model,
            temperature=temp,
        )

        try:
            llm_started = time.monotonic()
            response_text = await self._call_llm(
                query=llm_query,
                model=selected_model,
                temperature=temp,
                max_tokens=tokens,
            )
            if emit:
                await emit(
                    "telemetry",
                    {
                        "agent_name": self.name,
                        "duration_ms": int((time.monotonic() - llm_started) * 1000),
                        "token_count": self.last_usage,
                    },
                )
            # Content safety (Phase 9): checked before the answer is stored to
            # memory or returned to the caller. Blocked responses never reach
            # either path — the exception aborts this run.
            if get_settings().content_safety_enabled:
                verdict = assess_content(response_text)
                if verdict.blocked:
                    logger.warning(
                        "agent_response_blocked",
                        agent=self.name,
                        categories=verdict.categories,
                    )
                    if emit:
                        await emit(
                            "moderation",
                            {"action": "blocked", "categories": verdict.categories},
                        )
                    raise ContentSafetyError(
                        verdict.reason or "Response withheld by content-safety policy.",
                        categories=verdict.categories,
                    )
                self.last_safety = verdict
                if verdict.flagged:
                    logger.warning(
                        "agent_response_flagged",
                        agent=self.name,
                        categories=verdict.categories,
                    )
                    if emit:
                        await emit(
                            "moderation",
                            {"action": "flagged", "categories": verdict.categories},
                        )
            if pipeline is not None and get_settings().memory_extraction_enabled:
                await self._store_memories(pipeline, query, response_text, user_id, emit)
            logger.info("agent_execution_success", agent=self.name, model=selected_model)
            return self.format_response(response_text, selected_model)
        except Exception as e:
            logger.exception("agent_execution_failure", agent=self.name, error=str(e))
            raise

    async def _retrieve_context(
        self,
        pipeline: MemoryPipeline,
        query: str,
        user_id: uuid.UUID | None,
        history: list[dict[str, str]] | None,
        emit: EmitFn | None,
        workspace_ids: list[uuid.UUID] | None = None,
    ) -> str:
        """Hybrid retrieval with SSE v2 events for every real sub-step."""
        if emit:
            await emit(
                "tool_call",
                {
                    "id": "retrieval",
                    "tool": "hybrid_retrieval",
                    "agent_name": self.name,
                    "input": {"query": query[:200]},
                },
            )
        started = time.monotonic()
        retrieval = await pipeline.retrieve_and_fuse(
            query=query, user_id=user_id, history=history, workspace_ids=workspace_ids
        )
        if emit:
            await emit(
                "tool_result",
                {
                    "id": "retrieval",
                    "tool": "hybrid_retrieval",
                    "duration_ms": int((time.monotonic() - started) * 1000),
                    "output": {
                        "memories": retrieval.memory_count,
                        "chunks": retrieval.chunk_count,
                    },
                },
            )
            for index, chunk in enumerate(retrieval.chunks):
                document_id = chunk.metadata.get("document_id")
                await emit(
                    "citation",
                    {
                        "source": {
                            "index": index + 1,
                            "kind": "document",
                            "chunk_id": str(chunk.source_id) if chunk.source_id else None,
                            "document_id": str(document_id) if document_id else None,
                            "filename": chunk.document_title,
                            "text": chunk.content[:280],
                            "score": round(chunk.hybrid_score, 4),
                        }
                    },
                )
            if retrieval.memories:
                await emit(
                    "context_update",
                    {"message": f"Recalled {len(retrieval.memories)} memories"},
                )
                for ranked in retrieval.memories[:5]:
                    await emit(
                        "source",
                        {
                            "source": {
                                "kind": "memory",
                                "text": ranked.memory.content[:200],
                                "score": round(ranked.score, 4),
                            }
                        },
                    )
        from app.memory.retrieval_fusion import build_grounded_prompt

        return build_grounded_prompt(query, retrieval.context, retrieval.route)

    async def _store_memories(
        self,
        pipeline: MemoryPipeline,
        query: str,
        response_text: str,
        user_id: uuid.UUID | None,
        emit: EmitFn | None,
    ) -> None:
        """Memory write path with SSE v2 events around the real extraction."""
        if emit:
            await emit(
                "tool_call",
                {
                    "id": "memory-write",
                    "tool": "memory_write",
                    "agent_name": self.name,
                    "input": {},
                },
            )
        started = time.monotonic()
        interaction = await pipeline.process_interaction(
            user_message=query,
            assistant_response=response_text,
            user_id=user_id,
        )
        if emit:
            await emit(
                "tool_result",
                {
                    "id": "memory-write",
                    "tool": "memory_write",
                    "duration_ms": int((time.monotonic() - started) * 1000),
                    "output": {"stored": interaction.stored_count},
                },
            )

    async def execute(
        self,
        query: str,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        db: AsyncSession | None = None,
        user_id: uuid.UUID | None = None,
    ) -> str:
        """Compatibility wrapper for Phase 1 callers that expected raw text."""
        result = await self.run(
            query=query,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            db=db,
            user_id=user_id,
        )
        return result.response

    def format_response(self, response: str, model_used: str) -> AgentRunResult:
        """Format provider output into the shared agent response contract."""
        return AgentRunResult(
            agent_name=self.name,
            response=response.strip(),
            model_used=model_used,
            flagged=self.last_safety.flagged,
            flagged_categories=self.last_safety.categories,
        )

    async def _call_llm(
        self,
        query: str,
        model: str,
        temperature: float,
        max_tokens: int | None,
    ) -> str:
        """Route to the resolved provider (see :func:`resolve_llm_provider`)."""
        settings = get_settings()
        provider = resolve_llm_provider(model, settings)

        if provider == "anthropic":
            if not settings.anthropic_api_key:
                raise AgentConfigurationError("Anthropic API key is missing or not configured")
            return await self._call_anthropic(
                query=query,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                api_key=settings.anthropic_api_key,
            )

        api_key = {
            "openai": settings.openai_api_key,
            "groq": settings.groq_api_key,
            "together": settings.together_api_key,
        }.get(provider)
        url = _OPENAI_COMPATIBLE_ENDPOINTS.get(provider)
        if url is None:
            raise AgentConfigurationError(f"Unsupported LLM provider '{provider}'")
        if not api_key:
            display = _PROVIDER_DISPLAY_NAMES.get(provider, provider.title())
            raise AgentConfigurationError(f"{display} API key is missing or not configured")

        return await self._call_openai_compatible(
            query=query,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            api_key=api_key,
            url=url,
        )

    async def _call_openai_compatible(
        self,
        query: str,
        model: str,
        temperature: float,
        max_tokens: int | None,
        api_key: str,
        url: str,
    ) -> str:
        """Call standard OpenAI / OpenAI-compatible Chat Completions API."""
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        payload: dict[str, object] = {
            "model": model,
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": query},
            ],
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.post(url, headers=headers, json=payload)
                if response.status_code != 200:
                    raise AgentLLMCallError(
                        f"LLM API returned status {response.status_code}: {response.text}",
                        code="agent_llm_call_error",
                    )
                data = response.json()
                usage = data.get("usage") or {}
                if isinstance(usage.get("total_tokens"), int):
                    self.last_usage = usage["total_tokens"]
                return str(data["choices"][0]["message"]["content"])
        except httpx.HTTPError as e:
            raise AgentLLMCallError(
                f"HTTP request to LLM failed: {e}", code="agent_llm_call_error"
            ) from e

    async def _call_anthropic(
        self,
        query: str,
        model: str,
        temperature: float,
        max_tokens: int | None,
        api_key: str,
    ) -> str:
        """Call Anthropic Messages API."""
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

        payload: dict[str, object] = {
            "model": model,
            "system": self.system_prompt,
            "messages": [
                {"role": "user", "content": query},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens or 4096,
        }

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers=headers,
                    json=payload,
                )
                if response.status_code != 200:
                    raise AgentLLMCallError(
                        f"LLM API returned status {response.status_code}: {response.text}",
                        code="agent_llm_call_error",
                    )
                data = response.json()
                usage = data.get("usage") or {}
                input_tokens = usage.get("input_tokens")
                output_tokens = usage.get("output_tokens")
                if isinstance(input_tokens, int) and isinstance(output_tokens, int):
                    self.last_usage = input_tokens + output_tokens
                return str(data["content"][0]["text"])
        except httpx.HTTPError as e:
            raise AgentLLMCallError(
                f"HTTP request to LLM failed: {e}", code="agent_llm_call_error"
            ) from e
