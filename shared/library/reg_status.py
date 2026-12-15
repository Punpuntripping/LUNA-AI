"""Regulation status lines for the agent pipeline: repeal, and drafts.

``regulations_v2.status_class`` is the corpus's lifecycle field. Before this
module it was read by the public library's status badge and by nothing at all
in the agent pipeline — so a repealed «ملغي» regulation was retrieved,
reranked, cited and synthesized exactly as though it were current law.

Two vocabularies live here, for DIFFERENT audiences.

**Repeal** — :func:`status_line`. Reaches every model that reads a regulation,
the rerankers included::

    status_class = 'cancelled'   ->  ملغي — لم يعد سارياً
    everything else              ->  ""

**Drafts** — :func:`draft_line`. ``consultation_ended`` (981 rows, every one from
the Istitlaa public-consultation platform), ``under_consultation`` (2) and
``in_progress`` (3). «منتهي» on Istitlaa means only that the comment window
closed; it says nothing about whether the text was issued later, so the line
says «draft, issuance not verified», never «not in force». Deep search's RPC no
longer returns drafts (migration 250, owner 2026-12-15); the line is for every
path that can still bring one to an agent: the planner's pinned texts,
«البحث التكميلي» carried and recalled sources, simple search, ``fetch_article``,
the writer's reference lines, the extended merger and the artifact analyzer.

The draft line is kept OUT of the reranker candidate blocks (owner decision
2026-11-18): a reranker judges topical fit. That is why it is a separate
function rather than a second branch of :func:`status_line` — the rerankers call
:func:`status_line` and must keep getting ``""`` for a draft.
:func:`status_note` is the combined form (repeal first, else draft) for a
surface with ONE status slot that is not a reranker.

Every function returns ``""`` for in-force and for unknown / null status, so
in-force material costs no extra prompt tokens and its prompt surface is
byte-identical to before.

``status_raw`` is the corpus's own free-text status. Repeal has TWO live
spellings — «ملغي» (4 rows) and «لاغي» (24 rows) — which is exactly why nothing
should ever switch on it. Switch on ``status_class``.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable

__all__ = [
    "REPEALED_STATUS_CLASS",
    "REPEALED_LABEL_AR",
    "DRAFT_STATUS_CLASSES",
    "DRAFT_CONSULTATION_LABEL_AR",
    "DRAFT_IN_PROGRESS_LABEL_AR",
    "DRAFT_LABELS_AR",
    "STATUS_HEADING_AR",
    "is_repealed",
    "is_draft",
    "is_draft_line",
    "status_line",
    "draft_line",
    "draft_md_line",
    "status_note",
    "read_status_classes",
]

logger = logging.getLogger(__name__)


#: The single ``status_class`` value meaning "repealed, no longer in force".
#: Covers both corpus spellings of the raw status («ملغي» and «لاغي»).
REPEALED_STATUS_CLASS = "cancelled"

#: What a model (and, via the reference projection, the reader) is told. Terse
#: on purpose — it rides on every block for a repealed regulation.
REPEALED_LABEL_AR = "ملغي — لم يعد سارياً"


def is_repealed(status_class: str | None) -> bool:
    """True only for a regulation the corpus records as repealed.

    Unknown / null -> ``False``. This is the permissive direction on purpose:
    the flag exists to raise an alarm about a *known* repeal, and inferring
    repeal from a missing or unrecognised status would put a false «ملغي» on
    current law — a worse error than staying silent.
    """
    return (status_class or "").strip() == REPEALED_STATUS_CLASS


def status_line(status_class: str | None, status_raw: str | None = None) -> str:
    """The status string embedded in prompts and rendered blocks.

    Returns ``""`` for every non-repealed regulation, so callers can emit the
    line unconditionally (``if line:``) and nothing changes for the ~99.7% of
    the corpus that was never repealed.

    Shape for a repealed regulation::

        ملغي — لم يعد سارياً (النص الأصلي: لاغي)

    ``status_raw`` is appended parenthetically when present — it is the wording
    the source page itself used, which is what a lawyer would go looking for.
    """
    if not is_repealed(status_class):
        return ""
    raw = (status_raw or "").strip()
    if raw and raw not in REPEALED_LABEL_AR:
        return f"{REPEALED_LABEL_AR} (النص الأصلي: {raw})"
    return REPEALED_LABEL_AR


#: A consultation draft (Istitlaa): the comment window closed, or was still
#: open at ingestion. The text was PUBLISHED FOR COMMENT; whether it was issued
#: afterwards, and in what wording, was not verified. Owner-approved 2026-11-18.
DRAFT_CONSULTATION_LABEL_AR = (
    "مسودة طرحت للاستطلاع العام — لم يتم التحقق من صدورها بصيغتها النهائية"
)

#: «جاري العمل على النظام» — a text still being prepared when it was ingested.
DRAFT_IN_PROGRESS_LABEL_AR = "مسودة قيد الإعداد — لم يتم التحقق من صدورها"

_DRAFT_LABELS: dict[str, str] = {
    "consultation_ended": DRAFT_CONSULTATION_LABEL_AR,
    "under_consultation": DRAFT_CONSULTATION_LABEL_AR,
    "in_progress": DRAFT_IN_PROGRESS_LABEL_AR,
}

#: Every ``status_class`` that marks a draft rather than an issued text — the
#: same three values migration 250 drops from ``search_topics_per_chunk``.
DRAFT_STATUS_CLASSES = frozenset(_DRAFT_LABELS)

#: The draft lines themselves, to tell a draft line from a repeal line once it
#: has been stored in a single status slot (``reg_status``).
DRAFT_LABELS_AR = frozenset(_DRAFT_LABELS.values())

#: The heading of the status line in a markdown text — the same words the
#: reranker framing uses for a repeal, so one text never names it twice.
STATUS_HEADING_AR = "حالة النظام"


def is_draft(status_class: str | None) -> bool:
    """True only for a regulation the corpus records as a draft.

    Unknown / null -> ``False`` — the same permissive direction as
    :func:`is_repealed`: the line raises an alarm about a KNOWN draft, and
    guessing one from a missing status would cast doubt on law in force.
    """
    return (status_class or "").strip() in DRAFT_STATUS_CLASSES


def draft_line(status_class: str | None) -> str:
    """The draft label, or ``""`` for anything that is not a draft.

    NEVER call this from a reranker block — see the module docstring.
    """
    return _DRAFT_LABELS.get((status_class or "").strip(), "")


def is_draft_line(text: str | None) -> bool:
    """True when ``text`` is a draft label (not a repeal line, not empty)."""
    return (text or "").strip() in DRAFT_LABELS_AR


def draft_md_line(status_class: str | None) -> str:
    """``**حالة النظام:** <draft label>`` for a markdown text, or ``""``."""
    label = draft_line(status_class)
    return f"**{STATUS_HEADING_AR}:** {label}" if label else ""


def status_note(status_class: str | None, status_raw: str | None = None) -> str:
    """ONE status slot: the repeal line, else the draft line, else ``""``.

    Not for rerankers: it includes the draft line.
    """
    return status_line(status_class, status_raw) or draft_line(status_class)


#: Ids per ``in_`` read. PostgREST silently caps a read at 1,000 rows, and one
#: id is one row here, so any batch under that is safe.
_STATUS_BATCH = 200


def read_status_classes(supabase: Any, regulation_ids: Iterable[str]) -> dict[str, str]:
    """``{regulation id: status_class}`` for ``regulation_ids``, batched.

    Fail-soft: a failed batch is logged and left out, so its ids read as
    "unknown" — which every function above maps to ``""``. A read error must
    never surface as a claim about a law's validity.
    """
    ids = sorted({str(i).strip() for i in regulation_ids or () if i and str(i).strip()})
    out: dict[str, str] = {}
    for start in range(0, len(ids), _STATUS_BATCH):
        batch = ids[start:start + _STATUS_BATCH]
        try:
            rows = (
                supabase.table("regulations_v2")
                .select("id, status_class")
                .in_("id", batch)
                .execute()
                .data
            ) or []
            for row in rows:
                if isinstance(row, dict) and row.get("id"):
                    out[str(row["id"])] = str(row.get("status_class") or "")
        except Exception as exc:  # noqa: BLE001 — unknown status reads as no line
            logger.warning("reg_status: status read failed for %d ids: %s", len(batch), exc)
    return out
