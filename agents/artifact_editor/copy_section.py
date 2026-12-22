"""One section of a draft as a document of its own, word for word
(writer_lead_drafts.md, owner 2026-12-23: copied unless the user asks for more).

No model touches the text: the planner names the headings, code cuts the lines.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

_HASH = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
#: A line that is only bold text is a heading too; it ends at any other heading.
_BOLD = re.compile(r"^\s{0,3}(?:\*\*|__)(.+?)(?:\*\*|__)\s*:?\s*$")
_BOLD_LEVEL = 7
_MARKS = re.compile(r"[\u064b-\u0652\u0640*_#:.،؛«»\"'()\[\]]")
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_TITLE_MAX = 200


@dataclass(frozen=True)
class _Heading:
    line: int
    level: int
    text: str


def _headings(lines: list[str]) -> list[_Heading]:
    out = []
    for i, line in enumerate(lines):
        if m := _HASH.match(line):
            out.append(_Heading(i, len(m[1]), m[2]))
        elif m := _BOLD.match(line):
            out.append(_Heading(i, _BOLD_LEVEL, m[1]))
    return out


def _key(text: str) -> str:
    return " ".join(_MARKS.sub(" ", text.translate(_DIGITS)).split())


def _clean(text: str) -> str:
    return " ".join(re.sub(r"[*_#]", "", text).split()).strip(" :")


def heading_list(md: str) -> list[str]:
    return [_clean(h.text) for h in _headings(md.splitlines())]


def cut_sections(md: str, wanted: list[str]) -> tuple[str, list[str]] | None:
    """The named sections in the document's order, and their headings. None when a
    name matches no heading, or more than one."""
    lines = md.splitlines()
    heads = _headings(lines)
    picked: list[_Heading] = []
    for name in wanted:
        key = _key(name)
        found = [h for h in heads if _key(h.text) == key]
        if not found and key:
            found = [h for h in heads if f" {key} " in f" {_key(h.text)} "]
        if len(found) != 1:
            return None
        picked.append(found[0])
    parts, names, covered = [], [], -1
    for h in sorted(set(picked), key=lambda h: h.line):
        if h.line < covered:
            continue  # inside a section already taken
        end = next((n.line for n in heads if n.line > h.line and n.level <= h.level), len(lines))
        body = lines[h.line:end]
        while body and (not body[-1].strip() or _RULE.match(body[-1])):
            body.pop()
        parts.append("\n".join(body))
        names.append(_clean(h.text))
        covered = end
    return ("\n\n".join(parts), names) if parts else None


def copy_section(
    supabase, *, item_id: str, headings: list[str], user_id: str, conversation_id: str,
    message_id: str | None, change_label: str | None,
) -> tuple[dict, list[str]] | None:
    """Save the sections as draft 1 of a new document and return its row and the
    headings. ``headings`` are REAL text. None when nothing was saved."""
    from agents.artifact_editor.drafts import insert_next_draft
    from agents.artifact_editor.summarize import _copy_references, _fetch_source

    try:
        source = _fetch_source(supabase, item_id, user_id, conversation_id, with_thread=True)
        cut = cut_sections((source or {}).get("content_md") or "", headings)
        if cut is None:
            return None
        text, names = cut
        title = f"{'، '.join(names)} — {(source.get('title') or 'مستند').strip()}"
        row = insert_next_draft(
            supabase, source={**source, "title": title[:_TITLE_MAX]}, source_id=item_id, user_id=str(user_id),
            conversation_id=conversation_id, message_id=message_id, content_md=text,
            change_label=change_label, origin_key="copied_from", new_document=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("copy_section: failed for %s: %s", item_id, exc, exc_info=True)
        return None
    if not row.get("item_id"):
        return None
    _copy_references(supabase, item_id, str(row["item_id"]))
    return row, names


__all__ = ["copy_section", "cut_sections", "heading_list"]
