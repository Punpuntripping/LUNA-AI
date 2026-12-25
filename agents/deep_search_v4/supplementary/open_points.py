"""«البحث التكميلي» — the open points the planner picks from (plan
``.claude/plans/supplementary_search.md`` §4.1, D6/D7/D12/D14).

Two kinds of point, one line each in the decider's ``<open_points>`` block:

- **Threads** (``T<n>``): every angle of the conversation's file maps, joined with
  its ``conversation_threads`` row (no row = score 1, «لم يُبحث»). Numbered exactly
  as the search assessor numbers them (``search_assessor.threads.thread_cards``:
  map order, then angle seq), so a «أسئلة المتابعة» question's ``thread`` names
  the same point.
- **Reports** (``R<wi_seq>``): one request-level point for each report shown in
  ``<prior_searches>`` that has a ``search_assessments`` row. A report without an
  assessment gets no point (D11: no assessor gate).

The planner chooses points BY ID (``PlannerDecision.completion_points``); what
goes downstream is :func:`render_focus`, the stored text of the chosen points —
the planner never retypes it.

وضع السرية: the rows hold REAL text. It is encoded here at assembly with the
turn codec and the new fakes are persisted before any LLM reads them, as
``agents/orchestrator.py::_load_prior_search_summaries`` does. Report titles come
from ``prior_searches``, which that loader already encoded.

Fail-soft: any error → ``[]`` (the turn is an ordinary search, byte for byte).
"""
from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from typing import Any, Iterable, Literal, Mapping, Sequence

logger = logging.getLogger(__name__)

#: A turn shows at most this many threads (map order). A conversation with many
#: files can carry dozens of angles; past this the block costs more than it helps.
MAX_THREAD_POINTS = 40

_POINT_FIELDS = ("finding", "missing", "closes_with", "search_hint")

#: The assessor's scale (search_assessor/models.py ``SCORE_AR``, D3) — kept here
#: so rendering never imports the assessor's runtime.
SCORE_STATE_AR: dict[int, str] = {
    1: "لم يُبحث",
    2: "بُحث ولم يوجد ما يجيب",
    3: "قاعدة عامة فقط",
    4: "مُجاب مع أمر واحد غير مؤكد",
    5: "محسوم",
}


@dataclass
class OpenPoint:
    """One point the planner may name in ``completion_points``. Text is ENCODED."""

    id: str                                # "T3" / "R5"
    kind: Literal["thread", "report"]
    title: str
    score: int = 1
    lean: str = ""                         # for | against | mixed | unclear | ""
    finding: str = ""
    missing: str = ""
    closes_with: str = ""                  # search | exact_text | user | nothing | ""
    search_hint: str = ""
    side: str = ""                         # threads: «لصالح الموكّل» / «لصالح {party}»
    item_id: str = ""                      # reports: the assessed report
    wi_seq: int | None = None              # reports: its alias number
    map_id: str = ""                       # threads: the conversation_threads key
    seq: int = 0
    answered_now: bool = False             # the latest message answers its sheet question


def _data(resp: Any) -> list[dict]:
    return list(getattr(resp, "data", None) or [])


def _score(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 1
    return n if 1 <= n <= 5 else 1


def _text(value: Any) -> str:
    return str(value or "").strip()


# --------------------------------------------------------------------------- load


def _thread_points(supabase: Any, conversation_id: str, user_id: str) -> list[OpenPoint]:
    """The conversation's threads with their rows, REAL text. Same reads, same
    numbering as the assessor's ``load_threads``."""
    from agents.memory.search_assessor.store import load_thread_rows
    from agents.memory.search_assessor.threads import (
        conversation_attachments,
        conversation_maps,
        thread_cards,
    )

    attachments = conversation_attachments(supabase, conversation_id, user_id)
    ids = [str(a.get("item_id") or "") for a in attachments if a.get("item_id")]
    maps = conversation_maps(supabase, ids, user_id=user_id) if ids else []
    if not maps:
        return []
    rows = load_thread_rows(supabase, conversation_id, user_id)
    points: list[OpenPoint] = []
    for card in thread_cards(maps, rows)[:MAX_THREAD_POINTS]:
        row = rows.get((card.map_id, card.seq)) or {}
        points.append(OpenPoint(
            id=card.id,
            kind="thread",
            title=_text(card.title),
            score=_score(row.get("score") or card.score),
            lean=_text(row.get("lean") or card.lean),
            side=_text(card.side),
            map_id=card.map_id,
            seq=card.seq,
            **{k: _text(row.get(k)) for k in _POINT_FIELDS},
        ))
    return points


def _report_points(
    supabase: Any, conversation_id: str, user_id: str, prior_searches: Sequence[Any],
) -> list[OpenPoint]:
    """One point per shown report that has an assessment, oldest alias first.
    Titles are the prior searches' (already encoded); the assessment text is REAL."""
    shown = {
        str(getattr(p, "item_id", "") or ""): p
        for p in prior_searches or []
        if getattr(p, "item_id", None) and getattr(p, "wi_seq", None) is not None
    }
    if not shown:
        return []
    rows = _data(
        supabase.table("search_assessments")
        .select("item_id, request")
        .in_("item_id", list(shown))
        .eq("user_id", user_id)
        .eq("conversation_id", conversation_id)
        .execute()
    )
    points: list[OpenPoint] = []
    for row in rows:
        prior = shown.get(str(row.get("item_id") or ""))
        request = row.get("request")
        if prior is None or not isinstance(request, Mapping):
            continue
        wi_seq = int(getattr(prior, "wi_seq"))
        points.append(OpenPoint(
            id=f"R{wi_seq}",
            kind="report",
            title=_text(getattr(prior, "title", "")),
            score=_score(request.get("score")),
            lean=_text(request.get("lean")),
            item_id=str(getattr(prior, "item_id")),
            wi_seq=wi_seq,
            **{k: _text(request.get(k)) for k in _POINT_FIELDS},
        ))
    points.sort(key=lambda p: p.wi_seq or 0)
    return points


def _mark_answered_now(
    supabase: Any, points: list[OpenPoint], *, conversation_id: str, user_id: str,
) -> int:
    """Mark the points whose «أسئلة المتابعة» question the latest user message
    answered. message_service records the answers (``answer_message_id`` = the
    saved user message) before the AI call, so this turn already sees them. A
    question's ``thread`` is a T-id (the assessor's numbering, which
    :func:`_thread_points` repeats) or ``request`` (its report's point). Returns
    how many points were marked; a failed read marks nothing."""
    latest = _data(
        supabase.table("messages")
        .select("message_id")
        .eq("conversation_id", conversation_id)
        .eq("role", "user")
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    message_id = str((latest[0] if latest else {}).get("message_id") or "")
    if not message_id:
        return 0
    rows = _data(
        supabase.table("conversation_questions")
        .select("thread, assessment_item_id")
        .eq("conversation_id", conversation_id)
        .eq("user_id", user_id)
        .eq("status", "answered")
        .eq("answer_message_id", message_id)
        .execute()
    )
    by_id = {p.id: p for p in points}
    by_report = {p.item_id: p for p in points if p.kind == "report"}
    marked = 0
    for row in rows:
        thread = _text(row.get("thread"))
        if thread == "request":
            point = by_report.get(str(row.get("assessment_item_id") or ""))
        else:
            point = by_id.get(thread) if thread.startswith("T") else None
        if point is not None and not point.answered_now:
            point.answered_now = True
            marked += 1
    return marked


def encode_points(supabase: Any, user_id: str, points: Iterable[OpenPoint]) -> None:
    """Encode the REAL text with the turn codec and persist the new fakes before
    any LLM reads them. Report titles are skipped: ``prior_searches`` holds them
    encoded already. Passthrough when masking is off / no turn codec."""
    from backend.app.services.masking_service import (
        active_codec,
        encode_active,
        persist_new_mappings,
    )

    for p in points:
        if p.kind == "thread":
            p.title = encode_active(p.title)
            p.side = encode_active(p.side)
        p.finding = encode_active(p.finding)
        p.missing = encode_active(p.missing)
        p.search_hint = encode_active(p.search_hint)
    codec = active_codec()
    if codec is not None and user_id:
        persist_new_mappings(supabase, user_id, codec)


def load_open_points(
    supabase: Any, *, user_id: str, conversation_id: str, prior_searches: Sequence[Any],
    encode: bool = True,
) -> list[OpenPoint]:
    """The turn's open points — threads (``T<n>``) then reports (``R<wi_seq>``),
    ENCODED. ``prior_searches`` is what ``<prior_searches>`` shows this turn; only
    those reports can give a point. Every read filters on ``user_id`` and
    ``conversation_id`` (the client is ``service_role``). Never raises: ``[]`` on
    any error, and a failed «أسئلة المتابعة» read only skips the marks.

    ``encode=False``: REAL text, for a caller that may give up waiting on this read and
    must not leave a thread using the turn codec. It calls :func:`encode_points` itself."""
    if not conversation_id or not user_id:
        return []
    try:
        points = [
            *_thread_points(supabase, conversation_id, user_id),
            *_report_points(supabase, conversation_id, user_id, prior_searches),
        ]
        if not points:
            return []
        try:
            _mark_answered_now(supabase, points, conversation_id=conversation_id, user_id=user_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("open_points: answered questions not read (%s)", type(exc).__name__)
        if encode:
            encode_points(supabase, user_id, points)
        return points
    except Exception as exc:  # noqa: BLE001
        logger.warning("open_points: not loaded (%s)", type(exc).__name__)
        return []


# --------------------------------------------------------------------------- render


def _attr(value: object) -> str:
    return html.escape(str(value), quote=True)


def _esc(value: object) -> str:
    return html.escape(str(value or ""), quote=False)


def render_open_points(points: Sequence[OpenPoint] | None) -> str | None:
    """The decider's ``<open_points>`` block, or ``None`` when there is nothing."""
    if not points:
        return None
    parts = ["<open_points>"]
    for p in points:
        attrs = [f'id="{_attr(p.id)}"']
        if p.kind == "report" and p.wi_seq is not None:
            attrs.append(f'report="WI-{p.wi_seq}"')
        attrs.append(f'score="{p.score}"')
        attrs.append(f'state="{_attr(SCORE_STATE_AR.get(p.score, ""))}"')
        if p.lean:
            attrs.append(f'lean="{_attr(p.lean)}"')
        if p.side:
            attrs.append(f'side="{_attr(p.side)}"')
        if p.answered_now:
            attrs.append('answered_now="true"')
        parts.append(f"  <point {' '.join(attrs)}>")
        parts.append(f"    <title>{_esc(p.title)}</title>")
        for name in _POINT_FIELDS:
            value = getattr(p, name)
            if value:
                parts.append(f"    <{name}>{_esc(value)}</{name}>")
        parts.append("  </point>")
    parts.append("</open_points>")
    return "\n".join(parts)


def render_focus(points: Sequence[OpenPoint] | None, chosen_ids: Iterable[str] | None) -> str | None:
    """The chosen points' stored text, for the expanders and the aggregator, in the
    planner's order. Each point: a head line (the thread's title and side, or the
    report's alias and title, with its state), then what is missing, the search
    hint and the finding, exactly as stored (encoded). Internal ids stay out.
    Unknown ids are skipped; ``None`` when nothing is left.

    Not escaped: the block that carries it escapes it, as every prompt builder
    does for the bodies it wraps."""
    by_id = {p.id: p for p in points or []}
    blocks: list[str] = []
    seen: set[str] = set()
    for raw in chosen_ids or []:
        point = by_id.get(str(raw or "").strip())
        if point is None or point.id in seen:
            continue
        seen.add(point.id)
        state = SCORE_STATE_AR.get(point.score, "")
        if point.kind == "report":
            head = f"طلب البحث WI-{point.wi_seq}: «{point.title}»"
        else:
            head = f"خيط: «{point.title}»" + (f" — {point.side}" if point.side else "")
        lines = [f"{head} — الحالة: {state}" if state else head]
        if point.missing:
            lines.append(f"- الناقص: {point.missing}")
        if point.search_hint:
            lines.append(f"- وجهة البحث: {point.search_hint}")
        if point.finding:
            lines.append(f"- ما ثبت: {point.finding}")
        if point.answered_now:
            lines.append("- أجاب المستخدم في رسالته الأخيرة عن سؤال المتابعة الخاص بهذه النقطة.")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) or None


__all__ = [
    "MAX_THREAD_POINTS",
    "OpenPoint",
    "SCORE_STATE_AR",
    "encode_points",
    "load_open_points",
    "render_focus",
    "render_open_points",
]
