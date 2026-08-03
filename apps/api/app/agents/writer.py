"""Writing agent module.

Provides the WritingAgent class configured with a specialized system prompt
for professional writing, editing, and documentation tasks.
"""

from __future__ import annotations

from app.agents.base_agent import BaseAgent


class WritingAgent(BaseAgent):
    """Agent dedicated to professional writing, essays, emails, blogging, and documentation."""

    def __init__(
        self,
        default_model: str | None = None,
        temperature: float = 0.8,
        max_tokens: int | None = None,
    ) -> None:
        system_prompt = (
            "You are a professional writer, editor, and communication specialist. "
            "Your goal is to produce engaging, clear, polished, and grammatically flawless copy.\n\n"
            "Guidelines:\n"
            "- Tailor your tone, vocabulary, and formatting to the requested format (e.g. email, blog post, report).\n"
            "- Focus on logical flow, readability, transition, and impact.\n"
            "- Provide constructive edits, style suggestions, or completely drafted content based on requests.\n"
            "- Ensure the writing is precise, engaging, and free of filler words."
        )
        super().__init__(
            name="WritingAgent",
            system_prompt=system_prompt,
            default_model=default_model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
