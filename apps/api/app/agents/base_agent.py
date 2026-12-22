"""Base agent module.

Provides the foundational BaseAgent class that coordinates system prompts,
model parameters, HTTP requests to LLM providers, and error handling.
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from opentelemetry import trace
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.breaker import Breaker, breakers
from app.agents.safety import SafetyVerdict, assess_content
from app.core.config import Settings, get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.core.observability import PROVIDER_EVENTS
from app.rag.retrieval.context import ContextRetriever, RetrievalResult, build_grounded_prompt
from app.rag.retrieval.query_rewriter import REWRITER_PROMPT
from app.services.usage import account, meter

logger = get_logger(__name__)

# Optional SSE v2 event sink: (event_name, payload) -> awaitable.
EmitFn = Callable[[str, dict[str, Any]], Awaitable[None]]
RetrievalHook = Callable[[RetrievalResult], Awaitable[None]]


class AgentConfigurationError(AppError):
    """Raised when agent settings or API keys are missing or invalid."""

    status_code = 400
    code = "agent_configuration_error"


class AgentLLMCallError(AppError):
    """Raised when the LLM provider API call fails or returns an error status."""

    status_code = 502
    code = "agent_llm_call_error"


class ProviderUnavailable(AgentLLMCallError):
    pass


class AgentProviderBusy(AgentLLMCallError):
    status_code = 429
    code = "agent_provider_busy"


def _completion_data(response: httpx.Response) -> dict[str, Any]:
    # Provider bodies can contain prompts or account details. Only propagate
    # the status and a bounded, actionable message.
    if response.status_code == 429:
        raise AgentProviderBusy(
            "The model provider is rate limiting requests. Please try again later."
        )
    if response.status_code in (502, 503, 504):
        raise ProviderUnavailable("Model service temporarily unavailable.")
    if response.status_code != 200:
        raise AgentLLMCallError(f"The model provider returned status {response.status_code}.")
    data = response.json()
    if not isinstance(data, dict):
        raise AgentLLMCallError("The model provider returned an invalid response.")
    return data


def _answer_text(content: object) -> str:
    if not isinstance(content, str) or not content.strip():
        raise AgentLLMCallError("The model provider returned no answer. Please try again.")
    return content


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


def resolve_llm_provider(model: str, settings: Settings) -> str:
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
        self.answer_model: str | None = None
        self.split_usage: tuple[object, object] = (None, None)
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
        history: list[dict[str, str]] | None = None,
        emit: EmitFn | None = None,
        on_retrieval: RetrievalHook | None = None,
    ) -> AgentRunResult:
        """Run the agent's query against the LLM, managing configurations and failures.

        When a DB session is provided, the user's documents are retrieved and
        injected as grounded context before generation. When ``emit`` is
        provided, SSE v2 events are published at each real pipeline stage.
        """
        selected_model = self.get_model(model)
        temp = temperature if temperature is not None else self.temperature
        tokens = max_tokens if max_tokens is not None else self.max_tokens
        self.last_usage = None

        async def rewrite_query(prompt: str) -> str:
            rewriter = BaseAgent("QueryRewriter", REWRITER_PROMPT)
            return await rewriter._call_llm(
                query=prompt, model=selected_model, temperature=0.0, max_tokens=100
            )

        llm_query = query
        if db is not None:
            retriever = ContextRetriever(db, llm_caller=rewrite_query)
            retrieval = await self._retrieve_context(retriever, query, user_id, history, emit)
            llm_query = build_grounded_prompt(query, retrieval.context, retrieval.route)
            if on_retrieval is not None:
                await on_retrieval(retrieval)

        logger.info(
            "agent_execution_start",
            agent=self.name,
            model=selected_model,
            temperature=temp,
        )

        try:
            self.last_usage = None
            self.answer_model = None
            llm_started = time.monotonic()
            response_text = await self._call_llm(
                query=llm_query,
                model=selected_model,
                temperature=temp,
                max_tokens=tokens,
            )
            selected_model = self.answer_model or selected_model
            if emit:
                await emit(
                    "telemetry",
                    {
                        "agent_name": self.name,
                        "duration_ms": int((time.monotonic() - llm_started) * 1000),
                        "token_count": self.last_usage,
                    },
                )
            # Content safety (Phase 9): checked before the answer is returned.
            # A blocked response aborts this run.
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
            logger.info("agent_execution_success", agent=self.name, model=selected_model)
            return self.format_response(response_text, selected_model)
        except Exception as e:
            logger.exception("agent_execution_failure", agent=self.name, error=str(e))
            raise

    async def _retrieve_context(
        self,
        retriever: ContextRetriever,
        query: str,
        user_id: uuid.UUID | None,
        history: list[dict[str, str]] | None,
        emit: EmitFn | None,
    ) -> RetrievalResult:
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
        retrieval = await retriever.retrieve(query=query, user_id=user_id, history=history)
        if emit:
            await emit(
                "tool_result",
                {
                    "id": "retrieval",
                    "tool": "hybrid_retrieval",
                    "duration_ms": int((time.monotonic() - started) * 1000),
                    "output": {"chunks": retrieval.chunk_count},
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
                            "page_start": chunk.metadata.get("page_start"),
                            "page_end": chunk.metadata.get("page_end"),
                            "text": chunk.content[:280],
                            "score": round(chunk.hybrid_score, 4),
                        }
                    },
                )
        return retrieval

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

        fallback = (settings.fallback_provider, settings.fallback_model)
        try:
            async with asyncio.timeout(float(settings.provider_deadline_seconds)):
                for attempt in range(2):
                    breaker = breakers.setdefault(provider, Breaker())
                    retry = False
                    if not breaker.enter():
                        PROVIDER_EVENTS.labels(provider, "open").inc()
                        error: AgentLLMCallError = AgentProviderBusy(
                            "Model temporarily unavailable. Please retry later."
                        )
                    else:
                        self.last_usage = None
                        self.split_usage = (None, None)
                        current = meter.get()
                        if current:
                            current.calls += 1
                        try:
                            with trace.get_tracer(__name__).start_as_current_span(
                                "model.complete", attributes={"provider": provider}
                            ):
                                answer = await self._call_provider(
                                    provider, query, model, temperature, max_tokens
                                )
                        except (ProviderUnavailable, AgentProviderBusy) as exc:
                            breaker.failed()
                            PROVIDER_EVENTS.labels(provider, "unavailable").inc()
                            error = exc
                            retry = isinstance(exc, ProviderUnavailable)
                        except asyncio.CancelledError:
                            breaker.probing = False
                            raise
                        except Exception:
                            breaker.probing = False
                            PROVIDER_EVENTS.labels(provider, "error").inc()
                            raise
                        else:
                            breaker.passed()
                            PROVIDER_EVENTS.labels(provider, "success").inc()
                            account(provider, model, *self.split_usage, self.last_usage)
                            self.answer_model = model
                            return answer
                    if attempt:
                        raise error
                    if fallback[0] and fallback[1] and fallback[0] != provider:
                        provider, model = fallback[0], fallback[1]
                    elif retry:
                        await asyncio.sleep(random.uniform(0.1, 0.35))
                    else:
                        raise error
        except TimeoutError as exc:
            breaker.failed()
            PROVIDER_EVENTS.labels(provider, "timeout").inc()
            raise AgentLLMCallError("Model deadline exceeded.") from exc
        raise AgentLLMCallError("Model unavailable.")

    async def _call_provider(
        self, provider: str, query: str, model: str, temperature: float, max_tokens: int | None
    ) -> str:
        settings = get_settings()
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

        if provider == "gateway":
            if not settings.gateway_url:
                raise AgentConfigurationError("GATEWAY_URL is not configured")
            return await self._call_openai_compatible(
                query=query,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens or 2048,
                api_key=settings.gateway_api_key,
                url=settings.gateway_url.rstrip("/") + "/v1/chat/completions",
                trust_env=False,
            )

        if provider == "ollama":
            if model != settings.default_llm_model:
                raise AgentConfigurationError("Select the configured local model.")
            return await self._call_openai_compatible(
                query=query,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens or 2048,
                api_key="",
                url="http://127.0.0.1:11434/v1/chat/completions",
                socket=settings.ollama_socket,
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
        socket: str | None = None,
        trust_env: bool | None = None,
    ) -> str:
        """Call standard OpenAI / OpenAI-compatible Chat Completions API."""
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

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
            transport = httpx.AsyncHTTPTransport(uds=socket) if socket else None
            async with httpx.AsyncClient(
                timeout=60.0,
                transport=transport,
                trust_env=bool(api_key) if trust_env is None else trust_env,
            ) as client:
                response = await client.post(url, headers=headers, json=payload)
                data = _completion_data(response)
                usage = data.get("usage") or {}
                self.split_usage = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
                if isinstance(usage.get("total_tokens"), int):
                    self.last_usage = usage["total_tokens"]
                return _answer_text(data["choices"][0]["message"]["content"])
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise AgentLLMCallError("The model provider returned an invalid response.") from exc
        except httpx.HTTPError as e:
            raise AgentLLMCallError("Model connection failed.", code="agent_llm_call_error") from e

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
                data = _completion_data(response)
                usage = data.get("usage") or {}
                input_tokens = usage.get("input_tokens")
                output_tokens = usage.get("output_tokens")
                self.split_usage = (input_tokens, output_tokens)
                if isinstance(input_tokens, int) and isinstance(output_tokens, int):
                    self.last_usage = input_tokens + output_tokens
                return _answer_text(
                    "".join(block["text"] for block in data["content"] if "text" in block)
                )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise AgentLLMCallError("The model provider returned an invalid response.") from exc
        except httpx.HTTPError as e:
            raise AgentLLMCallError("Model connection failed.", code="agent_llm_call_error") from e
