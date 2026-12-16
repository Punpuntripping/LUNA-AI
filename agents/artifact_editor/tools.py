"""count_length — the editor's counting tool (editor_summarize.md D1).

Registered on both the surgical editor and the summarizer. With no ``text``
it counts the working document: the current draft (summary mode), else the
document as the editor last wrote it (edit mode), else the original. Counts
run on the text the agent sees (encoded space under masking, which keeps
lengths).
"""
from __future__ import annotations

from pydantic_ai import Agent, RunContext

from agents.artifact_editor.length import length_report


def working_text(deps) -> tuple[str, str]:
    """``(text, label)`` of the document the agent is working on now."""
    draft = getattr(deps, "draft_md", None)
    if draft is not None:
        return draft, "the current draft"
    current = getattr(deps, "current_md", None)
    if current is not None:
        return current, "the document after your edits"
    return getattr(deps, "artifact_content_md", "") or "", "the original document"


def register_count_length(agent: Agent) -> None:
    @agent.tool
    async def count_length(  # noqa: RUF029 — pure, nothing to await
        ctx: RunContext,
        text: str | None = None,
        target_chars: int | None = None,
        target_words: int | None = None,
    ) -> str:
        """Count words and characters exactly — never estimate a length yourself.

        Characters are counted on the text as the user copies it from the page
        (markdown symbols removed), spaces included: this is what «حرف» means.

        Args:
            text: A passage to count. Leave empty to count the whole working
                document (your current draft, or the document as it stands).
            target_chars: The user's character limit, if they gave one — the
                result then says whether the text is over, under or within it.
            target_words: The user's word limit, if they gave one.

        Returns:
            Totals (characters with and without spaces, words), the count per
            section, and the position against the target.
        """
        if text:
            return length_report(
                text,
                label="the passage",
                target_chars=target_chars,
                target_words=target_words,
                sections=False,
            )
        doc, label = working_text(ctx.deps)
        return length_report(
            doc, label=label, target_chars=target_chars, target_words=target_words
        )


__all__ = ["register_count_length", "working_text"]
