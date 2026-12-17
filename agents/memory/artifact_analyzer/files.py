"""The user's files on the analyzer path (plan analyzer_attachments.md D2–D4).

Read through the attachment agent, which already does what a file needs before a
model sees it: the scope (the user's own live ``kind='attachment'`` items of this
conversation, «الملفات» copies included), their text corrections, sections and
pages, and masking with the turn's codec. Its read tools and its word-for-word
quote check run unchanged on its own state (``AttachmentDeps``), which the
analyzer holds as ``AnalyzerDeps.attachments``: a file records what the model
has read of it, and a quote must lie inside what was read.

A file is shown whole when it is short (``WHOLE_FILE_MAX_CHARS``), else as an
outline, and only then are ``find`` / ``read_sections`` / ``read_pages`` offered.

Every import of ``agents.attachment_agent`` sits inside a function: that package
imports this one's ``verify`` while it loads.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import Agent, RunContext

from .deps import AnalyzerDeps
from .models import FILE_DOMAIN, AnalyzerCall, VerifiedQuote

#: A file label as the model may write it: «F1», «[F1]», or a section ref «F1·S7».
_FILE_LABEL_RE = re.compile(r"^\s*\[?\s*F\s*0*(\d+)(?!\d)", re.IGNORECASE)

_NEW_LINE = "Attached to the current message: {labels}."
_WHOLE = "whole text below"
_NO_TEXT = "{names} — no text extracted yet; cannot be read."
_NO_FILES = "No files in this conversation."


def _esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=False)


@dataclass
class LoadedFiles:
    #: ``AttachmentDeps`` holding the files with text, labelled F1… in upload
    #: order. None when no file has text.
    attachments: Any | None = None
    #: Titles (masked) of files with no text yet.
    without_text: list[str] = field(default_factory=list)
    #: Labels of the files that came with this message.
    new_labels: list[str] = field(default_factory=list)
    #: Some file is not given whole: the read tools are offered.
    tools: bool = False

    @property
    def files(self) -> list[Any]:
        return list(self.attachments.files.values()) if self.attachments is not None else []


def file_ids(call: AnalyzerCall) -> list[str]:
    """Every id the caller named, once. Which of them are files is the loader's call."""
    ids = [str(i) for i in (*call.file_item_ids, *call.new_file_item_ids) if i]
    return list(dict.fromkeys(ids))


def load_files(supabase: Any, call: AnalyzerCall) -> LoadedFiles | None:
    """The named ids that are the user's live attachments in this conversation.

    ``load_attachment_rows`` filters on user, conversation, ``kind='attachment'``
    and ``deleted_at`` (service-role client: those filters are the scope), so a
    report id, another user's file or a deleted one is simply not loaded. Raises
    on a failed workspace read: the analyzer then falls back to the search.
    None when nothing named is a file.
    """
    ids = file_ids(call)
    if not ids:
        return None
    from agents.attachment_agent.context import load_context, plan_files
    from agents.attachment_agent.deps import AttachmentDeps
    from agents.attachment_agent.models import AttachmentAgentCall

    loaded = load_context(supabase, AttachmentAgentCall(
        user_id=call.user_id,
        conversation_id=call.conversation_id,
        user_message=call.question,
        # Never empty here: an empty list would mean every attachment.
        item_ids=ids,
    ))
    if not loaded.files and not loaded.without_text:
        return None
    out = LoadedFiles(without_text=list(loaded.without_text))
    if loaded.files:
        out.attachments = AttachmentDeps(
            supabase=supabase,
            user_id=call.user_id,
            conversation_id=call.conversation_id,
            files={f.label: f for f in loaded.files},
        )
        new = {str(i) for i in call.new_file_item_ids}
        out.new_labels = [f.label for f in loaded.files if f.item_id in new]
        out.tools = any(mode != "whole" for mode in plan_files(loaded.files).values())
    return out


def _whole_block(f: Any) -> str:
    """A short file, whole. Marked read: it is quotable from the start."""
    head = [f"## {f.label} — «{f.title}»"]
    if f.wi:
        head.append(f.wi)
    if f.doc_type:
        head.append(f.doc_type)
    head += [f"{f.chars:,} chars", _WHOLE]
    f.given_whole = True
    f.mark_seen(0, len(f.view.text))
    return f'{_esc(" · ".join(head))}\n<text file="{f.label}">\n{_esc(f.view.text)}\n</text>'


def render_files_block(loaded: LoadedFiles | None) -> str:
    """<files> (and <files_without_text>) for the turn message. Call it once: it
    marks the text it shows as read. "" when there is nothing to show.

    With no read tool on offer every file is short and shown whole, under a header
    that names no tool; otherwise the attachment agent's own rendering (whole
    texts, outlines with ``F1·S7`` refs), whose lines point at its tools.
    """
    if loaded is None:
        return ""
    from agents.attachment_agent.context import render_files

    parts: list[str] = []
    files = loaded.files
    if files:
        body: list[str] = []
        if loaded.new_labels:
            body.append(_NEW_LINE.format(labels=", ".join(loaded.new_labels)))
        if loaded.tools:
            body.append(render_files(files))
        else:
            body.extend(_whole_block(f) for f in files)
        parts.append("<files>\n" + "\n\n".join(body) + "\n</files>")
    if loaded.without_text:
        names = "، ".join(f"«{t}»" for t in loaded.without_text)
        parts.append(f"<files_without_text>{_esc(_NO_TEXT.format(names=names))}</files_without_text>")
    return "\n\n".join(parts)


# ── Quotes (D4) ──────────────────────────────────────────────────────────────


def file_label(source: str | None) -> str | None:
    """«F1», «[F1]» or «F1·S7» → "F1". None for anything else."""
    m = _FILE_LABEL_RE.match(source or "")
    return f"F{int(m.group(1))}" if m else None


def is_file_quote(deps: AnalyzerDeps, source: str | None) -> bool:
    return deps.attachments is not None and file_label(source) is not None


def verify_file_quote(deps: AnalyzerDeps, source: str, text: str) -> VerifiedQuote | None:
    """Word for word in what the model read of a file, in the masked text it read.

    The attachment agent's check: layout and letter / digit shapes are ignored,
    nothing else, and the passage must lie inside a range a tool returned (or a
    file given whole). The quote keeps the file's own words at the match. Tried in
    the named file first, then the others: a wrong label does not drop a true quote.
    """
    label = file_label(source)
    if deps.attachments is None or label is None:
        return None
    from agents.attachment_agent.output import QuoteLLM as FileQuoteLLM
    from agents.attachment_agent.verify import locate_quote, quote_out

    located, _why = locate_quote(deps.attachments, FileQuoteLLM(file=label, text=text))
    if located is None:
        return None
    out = quote_out(located)
    if not out.text:
        return None
    return VerifiedQuote(
        text=out.text,
        source_name=out.file_title,
        domain=FILE_DOMAIN,
        open_key=out.item_id,
    )


# ── Read tools (only when a file is not given whole) ─────────────────────────


def register_file_tools(agent: Agent[AnalyzerDeps, Any]) -> None:
    @agent.tool
    async def find(ctx: RunContext[AnalyzerDeps], phrase: str, files: list[str] | None = None) -> str:
        """Search the FULL text of the user's files (<files>) for a word or phrase.

        Tashkeel, alef / hamza forms, ة/ه and ى/ي are ignored, and Arabic-Indic and
        Latin digits match each other. Returns every hit (up to 20) with its file,
        section, page and about 300 characters around it. You may quote what it returns.

        Args:
            phrase: A short, distinctive word or phrase, as it would be written in the file.
            files: File labels to search, e.g. ["F1"]. Leave empty to search every file.
        """
        from agents.attachment_agent.tools import find_text

        if ctx.deps.attachments is None:
            return _NO_FILES
        return find_text(ctx.deps.attachments, phrase, files)

    @agent.tool
    async def read_sections(ctx: RunContext[AnalyzerDeps], refs: list[str]) -> str:
        """Read whole sections of a file from its <outline>. Ask for all you need in one call.

        Args:
            refs: Section refs as the outline writes them, e.g. ["F1·S7", "F1·S9"];
                a run as "F1·S7–S9".
        """
        from agents.attachment_agent.tools import read_sections_text

        if ctx.deps.attachments is None:
            return _NO_FILES
        return read_sections_text(ctx.deps.attachments, refs)

    @agent.tool
    async def read_pages(
        ctx: RunContext[AnalyzerDeps], file: str, from_page: int, to_page: int | None = None,
    ) -> str:
        """Read pages of one of the user's files. A file with no page numbers is read
        in numbered parts instead (its header says how many): pass part numbers the same way.

        Args:
            file: The file label, e.g. "F1".
            from_page: First page (or part), 1-based.
            to_page: Last page (or part), inclusive. Empty = only from_page.
        """
        from agents.attachment_agent.tools import read_pages_text

        if ctx.deps.attachments is None:
            return _NO_FILES
        return read_pages_text(ctx.deps.attachments, file, from_page, to_page)


__all__ = [
    "LoadedFiles",
    "file_ids",
    "file_label",
    "is_file_quote",
    "load_files",
    "register_file_tools",
    "render_files_block",
    "verify_file_quote",
]
