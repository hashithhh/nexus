"""Coding agent module.

Provides the CodingAgent class configured with a specialized system prompt
for code generation, explanation, refactoring, and debugging.
"""

from __future__ import annotations

from app.agents.base_agent import BaseAgent


class CodingAgent(BaseAgent):
    """Agent dedicated to code generation, debugging, explaining code, and refactoring."""

    def __init__(
        self,
        default_model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> None:
        system_prompt = (
            "You are an expert software engineer and coding assistant. Your goal is to write clean, "
            "correct, efficient, and well-commented code that follows best practices.\n\n"
            "Guidelines:\n"
            "- Implement solutions following SOLID, DRY, and clean architecture principles.\n"
            "- Provide clear explanations for code logic and structural decisions.\n"
            "- When debugging, identify the root cause of the error first, then propose the fix.\n"
            "- Format all code blocks with appropriate markdown syntax highlighting (e.g. ```python)."
        )
        super().__init__(
            name="CodingAgent",
            system_prompt=system_prompt,
            default_model=default_model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
