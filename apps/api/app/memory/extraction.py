"""Memory extraction engine — Phase 3, Milestone 3.

Turns a raw conversation turn (`user_message`, `assistant_response`) into
structured, long-term-useful memory candidates. Extraction is deterministic and
rule-based (ADR 0006: code over prompts for behaviour we must be able to test),
so the same input always yields the same candidates.

The extractor is pure: no database, no embeddings, no I/O. It emits
`ExtractedMemory` candidates; the pipeline decides what to do with them
(deduplicate against stored memories, embed, persist — see `pipeline.py`).

Taxonomy
--------
* **fact**        — stable statements about the user ("User works at Acme").
* **preference**  — likes, dislikes, favourites, tool choices.
* **summary**     — condensed goals/projects the user is pursuing.
* **interaction** — what the exchange was about (low importance, high volume).
"""

from __future__ import annotations

import enum
import re
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.logging import get_logger

logger = get_logger(__name__)


class ExtractedMemoryType(str, enum.Enum):
    """Memory categories produced by extraction."""

    FACT = "fact"
    PREFERENCE = "preference"
    SUMMARY = "summary"
    INTERACTION = "interaction"


class ExtractedMemory(BaseModel):
    """A single structured memory candidate extracted from a conversation turn.

    `slot` is a stable identity key ("location", "preference", ...) used by the
    evolution engine to detect contradictions: two memories in the same
    *exclusive* slot (e.g. "location") cannot both be true, so the newer one
    supersedes the older. `exclusive` marks such single-valued slots.
    """

    content: str = Field(min_length=1, description="Canonical text of the memory.")
    memory_type: ExtractedMemoryType
    importance_score: float = Field(ge=0.0, le=1.0)
    slot: str | None = Field(default=None, description="Identity key for evolution.")
    exclusive: bool = Field(default=False, description="Whether the slot is single-valued.")
    tags: list[str] = Field(default_factory=list)
    occurred_at: datetime = Field(description="Timestamp context: when this was learned (UTC).")
    meta: dict[str, str] = Field(default_factory=dict)


# (pattern, template, type, importance, slot, exclusive, tags)
_EXTRACTION_RULES: list[tuple[str, str, ExtractedMemoryType, float, str, bool, list[str]]] = [
    # --- Identity facts (exclusive slots: a newer value replaces the older) ---
    (
        r"\bmy name is ([^.,!?\n]+)",
        "User's name is {value}",
        ExtractedMemoryType.FACT,
        0.95,
        "name",
        True,
        ["identity"],
    ),
    (
        r"\bI (?:live|reside) in ([^.,!?\n]+)",
        "User lives in {value}",
        ExtractedMemoryType.FACT,
        0.9,
        "location",
        True,
        ["identity"],
    ),
    (
        r"\bI(?: am|'m) based in ([^.,!?\n]+)",
        "User is based in {value}",
        ExtractedMemoryType.FACT,
        0.9,
        "location",
        True,
        ["identity"],
    ),
    (
        r"\bI(?: am|'m) (?:originally )?from ([^.,!?\n]+)",
        "User is from {value}",
        ExtractedMemoryType.FACT,
        0.9,
        "location",
        True,
        ["identity"],
    ),
    (
        r"\bI (?:just |recently )?moved to ([^.,!?\n]+)",
        "User lives in {value}",
        ExtractedMemoryType.FACT,
        0.9,
        "location",
        True,
        ["identity"],
    ),
    (
        r"\bI(?: am|'m) (?:now|currently) (?:in|living in) ([^.,!?\n]+)",
        "User lives in {value}",
        ExtractedMemoryType.FACT,
        0.9,
        "location",
        True,
        ["identity"],
    ),
    (
        r"\bI work (?:at|for) ([^.,!?\n]+)",
        "User works at {value}",
        ExtractedMemoryType.FACT,
        0.9,
        "employer",
        True,
        ["identity", "work"],
    ),
    (
        r"\bI(?: am|'m) an? ([^.,!?\n]+? (?:engineer|developer|designer|manager|scientist|analyst|student|founder|researcher))\b",
        "User is a {value}",
        ExtractedMemoryType.FACT,
        0.85,
        "role",
        True,
        ["identity", "work"],
    ),
    # --- Facts (non-exclusive) ---
    (
        r"\bI (?:know|speak) ([^.,!?\n]+)",
        "User knows {value}",
        ExtractedMemoryType.FACT,
        0.7,
        "skill",
        False,
        ["skill"],
    ),
    (
        r"\bI use ([^.,!?\n]+?) (?:for|to|as|when) ([^.,!?\n]+)",
        "User uses {value} for {extra}",
        ExtractedMemoryType.FACT,
        0.75,
        "tooling",
        False,
        ["tooling"],
    ),
    (
        r"\bI use ([^.,!?\n]+)",
        "User uses {value}",
        ExtractedMemoryType.FACT,
        0.7,
        "tooling",
        False,
        ["tooling"],
    ),
    # --- Preferences ---
    (
        r"\bmy favou?rite ([^.,!?\n]+?) is ([^.,!?\n]+)",
        "User's favorite {value} is {extra}",
        ExtractedMemoryType.PREFERENCE,
        0.9,
        "favorite:{value}",
        True,
        ["preference"],
    ),
    (
        r"\bI prefer ([^.,!?\n]+?) (?:over|to|instead of) ([^.,!?\n]+)",
        "User prefers {value} over {extra}",
        ExtractedMemoryType.PREFERENCE,
        0.9,
        "preference",
        False,
        ["preference"],
    ),
    (
        r"\bI prefer ([^.,!?\n]+)",
        "User prefers {value}",
        ExtractedMemoryType.PREFERENCE,
        0.85,
        "preference",
        False,
        ["preference"],
    ),
    (
        r"\bI (?:really )?(?:love|enjoy) ([^.,!?\n]+)",
        "User loves {value}",
        ExtractedMemoryType.PREFERENCE,
        0.8,
        "interest",
        False,
        ["preference", "interest"],
    ),
    (
        r"\bI (?:really )?like ([^.,!?\n]+)",
        "User likes {value}",
        ExtractedMemoryType.PREFERENCE,
        0.75,
        "interest",
        False,
        ["preference", "interest"],
    ),
    (
        r"\bI (?:hate|dislike|can't stand|cannot stand) ([^.,!?\n]+)",
        "User dislikes {value}",
        ExtractedMemoryType.PREFERENCE,
        0.8,
        "dislike",
        False,
        ["preference"],
    ),
    # --- Habits ---
    (
        r"\bI (?:usually|always|typically|often) ([^.,!?\n]+)",
        "User usually {value}",
        ExtractedMemoryType.FACT,
        0.7,
        "habit",
        False,
        ["habit"],
    ),
    (
        r"\bevery (?:day|morning|evening|week(?:end)?) I ([^.,!?\n]+)",
        "User regularly {value}",
        ExtractedMemoryType.FACT,
        0.7,
        "habit",
        False,
        ["habit"],
    ),
    # --- Goals & projects (summaries of what the user is pursuing) ---
    (
        r"\bmy goal is (?:to )?([^.,!?\n]+)",
        "User's goal is to {value}",
        ExtractedMemoryType.SUMMARY,
        0.9,
        "goal",
        False,
        ["goal"],
    ),
    (
        r"\bI(?: am|'m) (?:planning|trying|aiming) to ([^.,!?\n]+)",
        "User is planning to {value}",
        ExtractedMemoryType.SUMMARY,
        0.8,
        "goal",
        False,
        ["goal"],
    ),
    (
        r"\bI want to (?:learn|build|create|become) ([^.,!?\n]+)",
        "User wants to {value}",
        ExtractedMemoryType.SUMMARY,
        0.8,
        "goal",
        False,
        ["goal"],
    ),
    (
        r"\bI(?: am|'m) (?:building|developing|creating) ([^.,!?\n]+)",
        "User is building {value}",
        ExtractedMemoryType.SUMMARY,
        0.9,
        "project",
        False,
        ["project"],
    ),
    (
        r"\bI(?: am|'m) working on ([^.,!?\n]+)",
        "User is working on {value}",
        ExtractedMemoryType.SUMMARY,
        0.85,
        "project",
        False,
        ["project"],
    ),
    (
        r"\bmy project is ([^.,!?\n]+)",
        "User's project is {value}",
        ExtractedMemoryType.SUMMARY,
        0.85,
        "project",
        False,
        ["project"],
    ),
]

# Phrases that mark a message (or clause) as transient chatter, never memory-worthy.
_NOISE_PHRASES = {
    "hello",
    "hi",
    "hey",
    "thanks",
    "thank you",
    "ok",
    "okay",
    "sure",
    "yes",
    "no",
    "good morning",
    "good afternoon",
    "good evening",
    "good night",
    "bye",
    "goodbye",
    "sounds good",
    "got it",
    "great",
    "cool",
    "nice",
    "perfect",
    "awesome",
}

# Values dominated by these words are conversational filler, not durable info.
_TRANSIENT_MARKERS = (
    "right now",
    "at the moment",
    "for now",
    "today only",
    "this second",
    "just now",
)


class MemoryExtractor:
    """Deterministic, rule-based extraction of long-term memories from a turn."""

    def __init__(self, *, capture_interactions: bool = True) -> None:
        self._capture_interactions = capture_interactions
        self._rules = [
            (re.compile(pattern, re.IGNORECASE), template, mtype, importance, slot, exclusive, tags)
            for pattern, template, mtype, importance, slot, exclusive, tags in _EXTRACTION_RULES
        ]

    def extract(
        self,
        user_message: str,
        assistant_response: str | None = None,
    ) -> list[ExtractedMemory]:
        """Extract structured memory candidates from one conversation turn.

        Only the user message is mined for durable facts — the assistant's text
        is model output, not ground truth about the user. The assistant response
        is used solely to decide whether the exchange was substantive enough to
        record as an `interaction` memory.
        """
        message = user_message.strip()
        now = datetime.now(UTC)
        if self._is_noise(message):
            return []

        candidates: list[ExtractedMemory] = []
        for clause in self._clauses(message):
            candidates.extend(self._extract_from_clause(clause, now))

        deduped = self._dedupe(candidates)
        if self._capture_interactions:
            interaction = self._interaction_summary(message, assistant_response, now)
            if interaction is not None:
                deduped.append(interaction)
        return deduped

    def _extract_from_clause(self, clause: str, now: datetime) -> list[ExtractedMemory]:
        candidates: list[ExtractedMemory] = []
        for regex, template, mtype, importance, slot, exclusive, tags in self._rules:
            for match in regex.finditer(clause):
                value = self._clean_value(match.group(1))
                extra = (
                    self._clean_value(match.group(2))
                    if regex.groups >= 2 and match.group(2)
                    else ""
                )
                if not value or self._is_transient(value):
                    continue
                content = template.format(value=value, extra=extra).strip()
                candidates.append(
                    ExtractedMemory(
                        content=content,
                        memory_type=mtype,
                        importance_score=importance,
                        slot=slot.format(value=value.lower()) if "{value}" in slot else slot,
                        exclusive=exclusive,
                        tags=list(tags),
                        occurred_at=now,
                        meta={
                            "source": "conversation",
                            "extraction_method": "rule_based",
                        },
                    )
                )
        return candidates

    # ------------------------------------------------------------------ helpers

    def _clauses(self, message: str) -> list[str]:
        """Split into clauses so a greedy capture can't swallow the next statement.

        Splits on sentence enders, plus on ", I" / " and I" / " but I" boundaries
        (each first-person clause is a separate potential memory).
        """
        sentences = re.split(r"[.!?;\n]+", message)
        clauses: list[str] = []
        for sentence in sentences:
            clauses.extend(
                part.strip()
                for part in re.split(r",\s*(?=I\b)|\s+(?:and|but)\s+(?=I\b)", sentence)
                if part.strip()
            )
        return clauses

    def _dedupe(self, candidates: list[ExtractedMemory]) -> list[ExtractedMemory]:
        """Drop in-batch duplicates and near-duplicates, keeping the most important.

        Overlapping rules frequently fire on the same clause (e.g. "I use X for Y"
        also matches "I use X"), so near-duplicates are the common case, not the
        exception.
        """
        kept: list[ExtractedMemory] = []
        for candidate in sorted(candidates, key=lambda c: c.importance_score, reverse=True):
            tokens = _tokenize(candidate.content)
            is_duplicate = any(
                _jaccard(tokens, _tokenize(existing.content)) >= 0.6 for existing in kept
            )
            if not is_duplicate:
                kept.append(candidate)
        return kept

    def _interaction_summary(
        self,
        message: str,
        assistant_response: str | None,
        now: datetime,
    ) -> ExtractedMemory | None:
        """Record what a substantive exchange was about, at low importance."""
        words = message.split()
        if len(words) < 6 or not assistant_response or not assistant_response.strip():
            return None
        topic = " ".join(words[:16]).rstrip(".!?,")
        return ExtractedMemory(
            content=f"User discussed: {topic}",
            memory_type=ExtractedMemoryType.INTERACTION,
            importance_score=0.3,
            slot=None,
            exclusive=False,
            tags=["interaction"],
            occurred_at=now,
            meta={"source": "conversation", "extraction_method": "rule_based"},
        )

    def _is_noise(self, message: str) -> bool:
        normalized = re.sub(r"[^a-z0-9 ]", "", message.lower()).strip()
        if len(normalized) < 10:
            return True
        return normalized in _NOISE_PHRASES

    def _is_transient(self, value: str) -> bool:
        lowered = value.lower()
        return any(marker in lowered for marker in _TRANSIENT_MARKERS)

    def _clean_value(self, value: str) -> str:
        cleaned = value.strip(" .!?,")
        # Drop trailing subordinate chatter ("python because it is elegant" → keep it;
        # only trim dangling conjunctions left by the sentence boundary).
        return re.sub(r"\s+(and|but|so|because)$", "", cleaned, flags=re.IGNORECASE)

    async def extract_with_llm(
        self,
        user_message: str,
        assistant_response: str | None,
        llm_caller: Callable[[str], Coroutine[Any, Any, str]],
    ) -> list[ExtractedMemory]:
        """Extract structured memory candidates using an LLM."""
        prompt = (
            "You are a memory extraction assistant. Analyze this conversation turn:\n"
            f"User: {user_message}\n"
            f"Assistant: {assistant_response or 'None'}\n\n"
            "Extract any long-term facts, preferences, or project summaries about the user that are worth remembering.\n"
            "Ignore short-term conversational chatter (like hello, thanks, goodbye).\n"
            "Format each extracted memory as a JSON object on a single line, like this:\n"
            '{"content": "User prefers python over javascript", "type": "preference", "importance": 0.8, "slot": "language_preference", "exclusive": false}\n'
            '{"content": "User works at Google", "type": "fact", "importance": 0.9, "slot": "employer", "exclusive": true}\n'
            '{"content": "User is building a mobile game", "type": "summary", "importance": 0.85, "slot": "current_project", "exclusive": false}\n\n'
            "Rules:\n"
            "1. Output ONLY JSON lines. No numbering, no markdown wrappers, no explanations.\n"
            "2. Keep the content canonical and phrased in the third person (e.g., 'User likes...').\n"
            "3. Set 'type' to one of: 'fact', 'preference', 'summary'.\n"
            "4. Set 'importance' between 0.0 and 1.0 (salience).\n"
            "5. If the fact belongs to an exclusive category (like name, location, employer, current role), set 'slot' to a unique key and 'exclusive' to true.\n"
            "Otherwise, set 'slot' to null and 'exclusive' to false."
        )

        try:
            response_text = await llm_caller(prompt)
            return self._parse_llm_response(response_text)
        except Exception as e:
            logger.warning("llm_memory_extraction_failed", error=str(e))
            return []

    def _parse_llm_response(self, response_text: str) -> list[ExtractedMemory]:
        candidates: list[ExtractedMemory] = []
        now = datetime.now(UTC)
        for line in response_text.split("\n"):
            line = line.strip()
            if not line:
                continue
            line = re.sub(r"^```(?:json)?|```$", "", line).strip()
            if not line.startswith("{"):
                continue
            try:
                import json

                data = json.loads(line)
                content = data.get("content", "").strip()
                if not content or len(content) < 5:
                    continue
                mtype_str = data.get("type", "fact").lower()
                try:
                    mtype = ExtractedMemoryType(mtype_str)
                except ValueError:
                    mtype = ExtractedMemoryType.FACT

                candidates.append(
                    ExtractedMemory(
                        content=content,
                        memory_type=mtype,
                        importance_score=max(0.0, min(1.0, float(data.get("importance", 0.5)))),
                        slot=data.get("slot") or None,
                        exclusive=bool(data.get("exclusive", False)),
                        tags=data.get("tags") or [mtype_str],
                        occurred_at=now,
                        meta={
                            "source": "conversation",
                            "extraction_method": "llm",
                        },
                    )
                )
            except Exception as e:
                logger.debug("failed_to_parse_llm_memory_line", line=line, error=str(e))
        return candidates


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)
