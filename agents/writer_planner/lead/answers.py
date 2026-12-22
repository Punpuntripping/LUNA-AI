"""Every question the user answered, word for word (writer_lead_drafts.md §3.5b).

The planner used to see an answer only through the chat, so compaction turned it
into a summary, and the writer never saw it. Both now read every ``answered`` row
of ``conversation_questions`` — the search's and the writer's — from the table.

* Nothing is shortened. When a very long conversation needs a bound, whole OLDEST
  answers are left out and a line says how many.
* Later statements win, so the list is ordered by when each was answered.
* Rows hold REAL text; the block is encoded with the turn codec here, and the
  runner persists the new mappings before a model reads it.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Any

logger = logging.getLogger(__name__)

TABLE = "conversation_questions"
#: Characters of rendered answers. ~15 full-length (4,000 character) answers.
MAX_CHARS = 60_000
_COLUMNS = (
    "question_id, text, why_open, options, answer, answer_message_id, asked_by, "
    "request_id, seq, created_at, updated_at"
)

_PLANNER_NOTE = (
    "Every question the user has answered in this conversation, in full, oldest "
    "first. This is the user's own word: an answer often says more than was asked "
    "(facts, deadlines, what to stress, wording to avoid) — use every part. A later "
    "statement wins over an earlier one. Never ask again what an answer settles. If "
    "two parts truly conflict and it changes the document, ask."
)
_EARLIER_NOTE = (
    "An answer marked for=\"an earlier writing request\" chose the length, tone, structure "
    "or what to keep for THAT document only: do not apply those choices now, even where the "
    "conversation memory repeats them. When nothing asked for now names a tone, keep the tone of "
    "the document this one is built on. Facts of the case in it still hold."
)
_EDIT_NOTE = (
    "Questions the user has answered in this conversation, in full, oldest first. They say what "
    "the user wants from this change; follow every part that is about it. They do not correct the "
    "draft: a value here that differs from the draft's is not a request to change the draft. "
    "Never mention the questions or the answers themselves in the document."
)
_WRITER_NOTE = (
    "Every question the user has answered in this conversation, in full, oldest "
    "first. This is the user's own word and binds the document as <plan> does: an "
    "answer often says more than was asked (facts, deadlines, what to stress, "
    "wording to avoid) — follow every part of it. A later statement wins over an "
    "earlier one, and over an older <plan> or <prior_draft>. Never mention the "
    "questions or the answers themselves in the document."
)


@dataclass(frozen=True)
class AnsweredQuestion:
    question_id: str
    asked_by: str
    questions: tuple[str, ...]
    options: tuple[str, ...] = ()
    choices: tuple[str, ...] = ()
    text: str = ""
    files: tuple[tuple[str, int | None], ...] = ()
    why_open: str = ""
    answered_at: str = ""
    request_id: str | None = None
    #: One typed message that answered several questions at once.
    typed: bool = False
    document_ids: tuple[str, ...] = field(default=(), repr=False)

    def is_earlier(self, current: "str | None") -> bool:
        """The writer asked it for another request than the one served now."""
        return self.asked_by == "writer" and self.request_id != current

    @property
    def only_choices(self) -> bool:
        return not self.text.strip() and not self.document_ids


def _labels(raw: Any) -> tuple[str, ...]:
    out = []
    for o in raw if isinstance(raw, list) else []:
        if isinstance(o, dict):
            label = str(o.get("label") or "").strip()
            description = str(o.get("description") or "").strip()
            o = f"{label} ({description})" if label and description else label
        if str(o or "").strip():
            out.append(str(o).strip())
    return tuple(out)


def _from_row(row: dict) -> AnsweredQuestion | None:
    answer = row.get("answer") if isinstance(row.get("answer"), dict) else {}
    choices = [str(c).strip() for c in answer.get("choices") or [] if str(c or "").strip()]
    single = str(answer.get("choice") or "").strip()
    if single and single not in choices:
        choices.insert(0, single)
    text = str(answer.get("text") or "")
    documents = tuple(str(i) for i in answer.get("document_ids") or [] if i)
    if not (choices or text.strip() or documents):
        return None
    return AnsweredQuestion(
        question_id=str(row.get("question_id") or ""),
        asked_by=str(row.get("asked_by") or "search"),
        questions=(str(row.get("text") or ""),),
        options=_labels(row.get("options")),
        choices=tuple(choices),
        text=text,
        why_open=str(row.get("why_open") or ""),
        answered_at=str(row.get("updated_at") or row.get("created_at") or ""),
        request_id=str(row.get("request_id") or "") or None,
        typed=bool(answer.get("typed")),
        document_ids=documents,
    )


def _merge_typed(items: list[AnsweredQuestion]) -> list[AnsweredQuestion]:
    """One typed reply stored on each question it answered is shown once."""
    out: list[AnsweredQuestion] = []
    for item in items:
        last = out[-1] if out else None
        if last and item.typed and last.typed and item.request_id == last.request_id and item.text == last.text:
            out[-1] = replace(
                last, questions=last.questions + item.questions, options=last.options + item.options,
            )
        else:
            out.append(item)
    return out


def load_answered(supabase: Any, *, user_id: str, conversation_id: str) -> list[AnsweredQuestion]:
    """Every answered question of the conversation, in the order answered.

    The service-role client bypasses RLS: both ids are filtered here. A failed read
    is tried once more, then raised — writing without the user's answers would look
    like ignoring them.
    """
    if not (user_id and conversation_id):
        return []

    def _read() -> list[dict]:
        return (
            supabase.table(TABLE).select(_COLUMNS)
            .eq("conversation_id", conversation_id).eq("user_id", user_id).eq("status", "answered")
            .order("updated_at", desc=False).order("seq", desc=False)
            .execute().data or []
        )

    try:
        rows = _read()
    except Exception as exc:  # noqa: BLE001
        logger.warning("writer lead: answered questions read failed (%s), trying again", type(exc).__name__)
        rows = _read()
    items = _merge_typed([a for a in (_from_row(r) for r in rows if isinstance(r, dict)) if a])
    return _with_files(supabase, items, user_id=user_id, conversation_id=conversation_id)


def _with_files(
    supabase: Any, items: list[AnsweredQuestion], *, user_id: str, conversation_id: str,
) -> list[AnsweredQuestion]:
    ids = sorted({i for a in items for i in a.document_ids})
    if not ids:
        return items
    try:
        rows = (
            supabase.table("workspace_items").select("item_id, title, wi_seq")
            .in_("item_id", ids).eq("conversation_id", conversation_id).eq("user_id", user_id)
            .is_("deleted_at", "null").execute().data or []
        )
    except Exception as exc:  # noqa: BLE001 — a name is missing, the answer is not
        logger.warning("writer lead: answer files read failed (%s)", type(exc).__name__)
        rows = []
    names = {str(r.get("item_id")): (str(r.get("title") or ""), r.get("wi_seq")) for r in rows}
    return [
        replace(a, files=tuple(names.get(i, ("ملف لم يعد متاحاً", None)) for i in a.document_ids))
        if a.document_ids else a
        for a in items
    ]


def _render_one(item: AnsweredQuestion, n: int, *, planner: bool, current: str | None) -> str:
    who = "the writer planner" if item.asked_by == "writer" else "the search"
    earlier = ' for="an earlier writing request"' if item.is_earlier(current) else ""
    lines = [f'<answer n="{n}" asked_by="{who}" date="{item.answered_at[:10]}"{earlier}>']
    lines += [f"question: {q}" for q in item.questions]
    if item.options:
        lines.append("choices offered: " + " | ".join(item.options))
    if item.choices:
        lines.append("picked: " + " | ".join(item.choices))
    if item.text.strip():
        lines += ["the user wrote:", item.text]
    if item.files:
        lines.append("files attached: " + " | ".join(
            f"«{name}» (WI-{seq})" if planner and seq is not None else f"«{name}»" for name, seq in item.files
        ))
    if planner and item.why_open:
        lines.append(f"why it was asked: {item.why_open}")
    lines.append("</answer>")
    return "\n".join(lines)


def finished_choices(items: list[AnsweredQuestion], current: str | None) -> str:
    """What was picked or typed for earlier writing requests, one line each, encoded."""
    from backend.app.services.masking_service import encode_active

    return encode_active("\n".join(
        f"- {' / '.join(a.questions)} → {' '.join('، '.join((*a.choices, a.text)).split())[:300]}"
        for a in items if a.is_earlier(current)
    ))


def render_answered(
    items: list[AnsweredQuestion], *, planner: bool, current: str | None = None, for_edit: bool = False,
    max_chars: int = MAX_CHARS,
) -> str:
    """The ``<answered_questions>`` block, encoded. ``""`` when nothing was answered.

    ``current``: the writer request being served; the writer's questions about any
    other one are marked. ``for_edit`` (the editor and the summarizer, which change
    a finished draft) leaves out those answered by a choice alone."""
    if for_edit:
        items = [a for a in items if not (a.is_earlier(current) and a.only_choices)]
    if not items:
        return ""
    blocks = [_render_one(a, n, planner=planner, current=current) for n, a in enumerate(items, start=1)]
    kept, size = [], 0
    for block in reversed(blocks):
        if kept and size + len(block) > max_chars:
            break
        kept.append(block)
        size += len(block)
    dropped = len(blocks) - len(kept)
    lines = ["<answered_questions>", _PLANNER_NOTE if planner else _EDIT_NOTE if for_edit else _WRITER_NOTE]
    if any(a.is_earlier(current) for a in items):
        lines.append(_EARLIER_NOTE)
    if dropped:
        lines.append(f"(The {dropped} oldest answers are not shown here, for length. Those shown are complete.)")
    lines += [*reversed(kept), "</answered_questions>"]
    from backend.app.services.masking_service import encode_active

    return encode_active("\n".join(lines))


__all__ = ["AnsweredQuestion", "MAX_CHARS", "finished_choices", "load_answered", "render_answered"]
