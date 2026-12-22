"""The router's prompt while the writer planner owns all writing
(writer_lead_drafts.md §3.4): everything about a written document is one dispatch to
``writing``, and the edit / summarize tools are gone.

Built from the router's own prompt by replacing whole lines and sections, so every
other rule stays the router's. An anchor that is no longer there raises: the caller
then keeps today's prompt AND today's tools, and a test fails first.
"""
from __future__ import annotations

_ALL_WRITING = (
    "- **Everything about a document we wrote goes to writing** (`DispatchAgent(agent_family=\"writing\", "
    "target_wi=\"WI-N\")`): a small change («بدل كلمة…»، «صحّح الاسم»، «احذف البند الثالث»)، a summary or a shorter "
    "version («لخصها»، «اختصرها إلى النصف»)، a longer or rewritten one («فصّل أكثر»، «حسّن الصياغة»)، one section on its "
    "own, going back to an earlier draft («رجّع المسودة الأولى»، «وين النسخة اللي قبل»)، and explaining the document or "
    "what changed in it. The writing specialist holds every draft, asks its own questions and picks the right draft: "
    "never ask about the size, never say a draft is missing, and do not open the document to answer yourself."
)

#: (first characters of the ONE line replaced, its replacement; None = the line goes).
_LINES: tuple[tuple[str, str | None], ...] = (
    ("- If the user refers to a document existing in the workspace and requests a **structural or expansive** change",
     _ALL_WRITING),
    ("- A **specific surgical** edit request (replacing a word",
     "- Any request about a document we wrote (change, shorten, expand, rewrite, take one section out, open an earlier "
     "draft, explain it) → `DispatchAgent(agent_family=\"writing\", target_wi=\"WI-N\")`"),
    ("- A request to **summarize or shorten** a written item, with or without a length", None),
    ("- A **structural or expansive** edit request, or one that needs new information",
     "- A search report asked for with more detail or new information → route DispatchAgent with `target_wi=\"WI-N\"`"),
    ("- If the user's current request is a **scoped surgical edit to the last tagged output**",
     "- If the tag's family is writing and the user's current request concerns that output in any way (a change, a "
     "summary, an expansion, a question about it) → route `DispatchAgent(agent_family=\"writing\")` with `target_wi` = "
     "the item's alias in the tag (WI-N)."),
    ("- If the user's current request is to **summarize or shorten the last tagged output**", None),
)
#: Sections that go, heading to the next heading.
_SECTIONS = (
    "## When to use the edit_artifact tool (surgical edit of an existing item):",
    "## When to use the summarize_artifact tool (a shorter copy of an existing written item):",
)
#: Phrases inside longer lines.
_PHRASES = (
    ("Summarizing or shortening a document **we wrote** (an item in the workspace) is not this: it has the "
     "`summarize_artifact` tool",
     "Summarizing or shortening a document **we wrote** also goes to writing, with `target_wi`; its subtype is ignored"),
    (" `edit_artifact` on such an item returns the same `PLAN LOCK` marker instead of an edit: nothing was changed — "
     "tell the user as that marker says.", ""),
    ("and call `edit_artifact` only when the user's current message asks for the change",
     "and route to writing only when the user's current message asks for the change"),
)
#: Present only with the attachment agent on.
_OPTIONAL_PHRASES = (
    ("Not `edit_artifact` (that edits our own outputs) and not a dispatch.", "Not a dispatch."),
)


def _one(text: str, needle: str) -> None:
    if text.count(needle) != 1:
        raise ValueError(f"router prompt: expected once, found {text.count(needle)}: {needle[:70]!r}")


def apply_writer_lead(prompt: str) -> str:
    """The router prompt with all writing sent to the writer planner."""
    for heading in _SECTIONS:
        _one(prompt, heading)
        start = prompt.index(heading)
        end = prompt.index("\n## ", start + len(heading)) + 1
        prompt = prompt[:start] + prompt[end:]
    lines = prompt.split("\n")
    for opening, replacement in _LINES:
        hits = [i for i, line in enumerate(lines) if line.startswith(opening)]
        if len(hits) != 1:
            raise ValueError(f"router prompt: expected one line, found {len(hits)}: {opening[:70]!r}")
        lines[hits[0]: hits[0] + 1] = [] if replacement is None else [replacement]
    prompt = "\n".join(lines)
    for old, new in _PHRASES:
        _one(prompt, old)
        prompt = prompt.replace(old, new)
    for old, new in _OPTIONAL_PHRASES:
        prompt = prompt.replace(old, new)
    for gone in ("edit_artifact", "summarize_artifact"):
        if gone in prompt:
            raise ValueError(f"router prompt still names {gone}")
    return prompt


__all__ = ["apply_writer_lead"]
