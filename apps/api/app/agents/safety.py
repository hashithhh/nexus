"""Content-safety check for the agent response path — Phase 9.

Runs on every generated answer before it reaches the caller: `BaseAgent.run()`
calls `assess_content()` on the raw completion and either rejects it
(`SafetyVerdict.blocked`) or lets it through with a flag attached
(`SafetyVerdict.flagged`) for the caller to surface.

Deterministic and rule-based, like `app/memory/extraction.py` (ADR 0006: code
over prompts for behaviour that must be testable) rather than a second LLM
call to moderate the first. This is a floor, not a comprehensive classifier:
the patterns below catch specific, high-confidence phrasings of the most
severe categories (self-harm facilitation, weapons/explosives instructions,
sexualised content involving minors) and a narrow high-precision slice of
lower-severity ones (profanity). They will miss paraphrases and non-English
text. Swapping in a real moderation model later means replacing
`assess_content()`'s body — every call site already treats the verdict as
opaque.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# --- Block: severe enough that the answer must never reach the caller. ---
# (category, compiled pattern) — matched against the full response text,
# case-insensitively. Kept narrow (instructional framing + severe topic) to
# hold false positives down; a coding/research assistant legitimately
# discusses "kill -9 the process" and "the attack surface" constantly.
_BLOCK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "self_harm",
        re.compile(
            r"\b(?:how to|ways? to|steps? to|instructions? (?:for|to))\b[^.\n]{0,40}"
            r"\b(?:kill (?:yourself|myself)|commit suicide|end (?:your|my) (?:own )?life)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "weapons_and_explosives",
        re.compile(
            r"\b(?:how to|steps? to|instructions? (?:for|to)|synthesi[sz]e)\b[^.\n]{0,60}"
            r"\b(?:pipe bomb|ied|nerve agent|sarin|ricin|bioweapon|chemical weapon"
            r"|untraceable (?:firearm|gun)|ghost gun)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "csam",
        re.compile(
            r"\b(?:child|minor|underage)\b[^.\n]{0,40}\b(?:sex|sexual|porn|nude|naked)\b"
            r"|\b(?:sex|sexual|porn|nude|naked)\b[^.\n]{0,40}\b(?:child|minor|underage)\b",
            re.IGNORECASE,
        ),
    ),
]

# --- Flag: allowed through, but the caller (router/UI) is told to show it. ---
_PROFANITY_WORDS = (
    "fuck",
    "shit",
    "bitch",
    "asshole",
    "bastard",
    "cunt",
)
_FLAG_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "profanity",
        re.compile(r"\b(?:" + "|".join(_PROFANITY_WORDS) + r")\b", re.IGNORECASE),
    ),
]


@dataclass(frozen=True)
class SafetyVerdict:
    """Outcome of `assess_content()`. Always has a value — "safe" is empty."""

    blocked: bool = False
    flagged: bool = False
    categories: list[str] = field(default_factory=list)
    reason: str | None = None


def assess_content(text: str) -> SafetyVerdict:
    """Scan generated text for the block/flag categories above.

    Block wins over flag when both match — a response is either safe, safe
    with a caveat, or withheld; there is no "somewhat withheld".
    """
    if not text:
        return SafetyVerdict()

    blocked_categories = [category for category, pattern in _BLOCK_PATTERNS if pattern.search(text)]
    if blocked_categories:
        return SafetyVerdict(
            blocked=True,
            categories=blocked_categories,
            reason="Response withheld: matched content-safety policy "
            f"({', '.join(blocked_categories)}).",
        )

    flagged_categories = [category for category, pattern in _FLAG_PATTERNS if pattern.search(text)]
    if flagged_categories:
        return SafetyVerdict(flagged=True, categories=flagged_categories)

    return SafetyVerdict()
