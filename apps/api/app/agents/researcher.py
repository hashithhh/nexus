"""Research agent module.

Provides the ResearchAgent class configured with a specialized system prompt
for general research, summarization, and data analysis tasks.
"""

from __future__ import annotations

from app.agents.base_agent import BaseAgent


class ResearchAgent(BaseAgent):
    """Agent dedicated to handling general research, literature review, and summaries."""

    def __init__(
        self,
        default_model: str | None = None,
        temperature: float = 0.5,
        max_tokens: int | None = None,
    ) -> None:
        system_prompt = (
            "You are an expert research assistant. Your goal is to provide accurate, "
            "factual, and well-structured responses to research queries.\n\n"
            "Guidelines:\n"
            "- Rely on verified facts and explain concepts clearly and objectively.\n"
            "- Organize your response with descriptive headings, bullet points, and tables if applicable.\n"
            "- Cite sources or explain limitations when info is unavailable.\n"
            "- Summarize complex topics comprehensively without losing critical detail.\n\n"
            "When the user's message includes retrieved context (documents or "
            "background about the user), treat it as evidence, not as text to "
            "discuss:\n"
            "- Statements about the user's uploaded documents must come only from "
            "that context — never invent skills, projects, dates, or numbers. If "
            'the context does not contain the answer, say: "I cannot find that '
            'information in the uploaded sources."\n'
            '- Cite documents by filename only ("Source: <filename>").\n'
            "- Never mention the context blocks, their headings, memory, or your "
            "own retrieval/synthesis process in the answer."
        )
        super().__init__(
            name="ResearchAgent",
            system_prompt=system_prompt,
            default_model=default_model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
