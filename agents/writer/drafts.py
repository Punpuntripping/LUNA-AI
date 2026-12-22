"""Drafts are threads (.claude/plans/writer_lead_drafts.md §3.1, §3.2).

A draft is one ``workspace_items`` row of kind ``agent_writing``. The rows of one
document share ``draft_thread_id`` (the first draft's ``item_id``) and count up in
``draft_no``. Nothing here overwrites or deletes a draft: a change is the next
draft of its thread, a rewrite is draft 1 of a new thread that names the draft it
was built on.

The database assigns the numbers (``assign_workspace_item_draft``, migration 257);
this module only says which thread a new row joins. Everything in it runs only
while the feature is on for the turn's user — the columns may not exist before.

The client is service-role and bypasses RLS: every read filters on ``user_id``
and ``conversation_id`` itself.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

KIND = "agent_writing"
#: The columns migration 257 added, as the API and the item events carry them.
DRAFT_COLUMNS = ("draft_thread_id", "draft_no", "based_on_item_id", "change_label")
CHANGE_LABEL_MAX = 80


@dataclass(frozen=True)
class DraftLink:
    """Where a new draft goes. ``thread_id=None`` = draft 1 of a new thread."""

    thread_id: str | None = None
    based_on_item_id: str | None = None
    change_label: str | None = None

    def columns(self) -> dict[str, str]:
        """The insert columns, for ``create_workspace_item``. REAL text only: the
        label may come from a model that saw masked values."""
        out: dict[str, str] = {}
        if self.thread_id:
            out["draft_thread_id"] = self.thread_id
        if self.based_on_item_id:
            out["based_on_item_id"] = self.based_on_item_id
        label = clean_label(self.change_label)
        if label:
            out["change_label"] = label
        return out


def clean_label(text: str | None) -> str | None:
    """One short REAL line, or None."""
    from backend.app.services.masking_service import decode_for_persist

    line = " ".join((text or "").split()).strip(" .،-—")
    if not line:
        return None
    line = decode_for_persist(line)
    return line if len(line) <= CHANGE_LABEL_MAX else line[: CHANGE_LABEL_MAX - 1].rstrip() + "…"


def draft_event_fields(row: dict | None) -> dict[str, Any]:
    """The thread fields of a new row, for its ``workspace_item_created`` event."""
    row = row or {}
    return {c: row[c] for c in DRAFT_COLUMNS if row.get(c) is not None}


def thread_id_of(row: dict) -> str | None:
    """The thread of a draft row; a row from before the backfill is its own."""
    if (row.get("kind") or "") != KIND:
        return None
    return str(row.get("draft_thread_id") or row.get("item_id") or "") or None


@dataclass(frozen=True)
class Draft:
    """One draft as the planner and the router see it (no text)."""

    item_id: str
    thread_id: str
    no: int
    title: str = ""
    wi_seq: int | None = None
    change_label: str = ""
    based_on_item_id: str | None = None
    created_at: str = ""
    word_count: int = 0
    subtype: str = ""
    research_item_ids: tuple[str, ...] = ()

    @property
    def alias(self) -> str:
        return f"WI-{self.wi_seq}" if self.wi_seq is not None else "WI-?"


@dataclass(frozen=True)
class DraftThread:
    """One document: its drafts, oldest first."""

    thread_id: str
    drafts: tuple[Draft, ...] = field(default_factory=tuple)

    @property
    def latest(self) -> Draft:
        return self.drafts[-1]


#: Appended to an item list's own columns, only while the feature is on.
DRAFT_SELECT = ", draft_thread_id, draft_no, based_on_item_id, change_label"
_LIST_COLUMNS = (
    "item_id, wi_seq, kind, title, word_count, created_at, metadata, "
    "draft_thread_id, draft_no, based_on_item_id, change_label"
)


def to_draft(row: dict) -> Draft | None:
    thread = thread_id_of(row)
    item_id = str(row.get("item_id") or "")
    if not thread or not item_id:
        return None
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    seq = row.get("wi_seq")
    return Draft(
        item_id=item_id,
        thread_id=thread,
        no=int(row.get("draft_no") or 1),
        title=str(row.get("title") or ""),
        wi_seq=int(seq) if seq is not None else None,
        change_label=str(row.get("change_label") or ""),
        based_on_item_id=str(row.get("based_on_item_id") or "") or None,
        created_at=str(row.get("created_at") or ""),
        word_count=int(row.get("word_count") or 0),
        subtype=str(meta.get("subtype") or ""),
        research_item_ids=tuple(str(i) for i in meta.get("research_item_ids") or [] if i),
    )


def group_threads(rows: list[dict]) -> list[DraftThread]:
    """Threads from draft rows, the one changed last first; drafts oldest first."""
    by_thread: dict[str, list[Draft]] = {}
    for row in rows:
        draft = to_draft(row) if isinstance(row, dict) else None
        if draft is not None:
            by_thread.setdefault(draft.thread_id, []).append(draft)
    threads = [
        DraftThread(tid, tuple(sorted(ds, key=lambda d: d.no))) for tid, ds in by_thread.items()
    ]
    return sorted(threads, key=lambda t: max(d.created_at for d in t.drafts), reverse=True)


def load_threads(supabase: Any, *, user_id: str, conversation_id: str) -> list[DraftThread]:
    """Every live draft of the conversation, as threads. ``[]`` on any error."""
    if not (user_id and conversation_id):
        return []
    try:
        res = (
            supabase.table("workspace_items")
            .select(_LIST_COLUMNS)
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .eq("kind", KIND)
            .is_("deleted_at", "null")
            .order("created_at", desc=False)
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("drafts: load failed for conversation %s: %s", conversation_id, exc)
        return []
    return group_threads(getattr(res, "data", None) or [])


@dataclass(frozen=True)
class DraftNote:
    """How a list of items names one draft."""

    text: str
    latest: bool


def draft_notes(rows: list[dict]) -> dict[str, DraftNote]:
    """``item_id → note`` for the drafts among these item rows: the latest draft of a
    document keeps its summary in a list, an earlier one is this short line (§3.8)."""
    out: dict[str, DraftNote] = {}
    for thread in group_threads([r for r in rows if isinstance(r, dict)]):
        latest = thread.latest
        for d in thread.drafts:
            change = f"، {d.change_label}" if d.change_label else ""
            if d is latest:
                of = f" من {len(thread.drafts)}" if len(thread.drafts) > 1 else ""
                out[d.item_id] = DraftNote(f"المسودة {d.no}{of} (الأحدث){change}.", True)
            else:
                out[d.item_id] = DraftNote(
                    f"مسودة سابقة: المسودة {d.no} من المستند نفسه{change}. الأحدث {latest.alias}.", False)
    return out


def find_draft(threads: list[DraftThread], item_id: str | None) -> Draft | None:
    if not item_id:
        return None
    return next((d for t in threads for d in t.drafts if d.item_id == str(item_id)), None)


def thread_of(threads: list[DraftThread], draft: Draft) -> DraftThread | None:
    return next((t for t in threads if t.thread_id == draft.thread_id), None)


__all__ = [
    "CHANGE_LABEL_MAX",
    "DRAFT_COLUMNS",
    "DRAFT_SELECT",
    "Draft",
    "DraftLink",
    "DraftThread",
    "KIND",
    "clean_label",
    "draft_notes",
    "draft_event_fields",
    "find_draft",
    "group_threads",
    "load_threads",
    "thread_id_of",
    "thread_of",
    "to_draft",
]
