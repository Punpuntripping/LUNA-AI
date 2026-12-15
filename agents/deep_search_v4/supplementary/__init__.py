"""«البحث التكميلي» — completion mode of deep search
(``.claude/plans/supplementary_search.md``).

:func:`build_bundle` assembles, in code and with no LLM call, what a completion
hands downstream: the chain of earlier reports (``chain``), their sub-queries
graded G1/G2/G3 (``grade``), the uncited sources to carry over (``carry``), and
the text for the expanders and the aggregator (``render``).
"""
from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from .carry import (
    carried_before_map,
    inject_carried,
    refresh_draft_status,
    select_carried,
    settle_exhausted,
)
from .chain import report_ref, resolve_chain
from .grade import cited_by_report, display_order, grade_chain
from .load import load_chain_data, load_report_rows
from .models import (
    CEILING,
    CHAIN_WINDOW,
    EXPANDER_LINE_CAP,
    MAX_PICKED,
    MAX_SUBQUERY_CHARS,
    CarriedSource,
    CompletionBundle,
    GradedSubQuery,
    ReportRef,
)
from .open_points import OpenPoint, load_open_points, render_focus, render_open_points
from .recall import (
    RecallRef,
    load_prior_refs,
    parse_ref_id,
    recalled_sources,
    recalled_text,
    render_cited_refs,
    with_draft_line,
)
from .render import CASE_DOMAINS, expander_body, split_sides, strip_refs

logger = logging.getLogger(__name__)


def _build(
    supabase: Any,
    user_id: str,
    conversation_id: str,
    picked_item_ids: list[str],
    focus_md: str | None,
    recalled: list[RecallRef],
) -> CompletionBundle | None:
    rows = load_report_rows(supabase, user_id=user_id, conversation_id=conversation_id)
    chain = resolve_chain(rows, picked_item_ids)
    if not chain.picked:
        logger.info("supplementary: no picked report is a live report of the conversation")
        return None

    data = load_chain_data(
        supabase,
        user_id=user_id,
        conversation_id=conversation_id,
        report_ids=[r.item_id for r in chain.reports],
        # A merged «بحث شامل» answer has no search of its own (D15).
        searched_ids=[r.item_id for r in chain.reports if not r.is_merged],
    )
    grading = grade_chain(chain, data)
    # D22: a source is carried at most once — over EVERY live report of the
    # conversation, not only the chain, so picking an older report does not
    # carry its sources a second time.
    carried_before = carried_before_map(report_ref(r) for r in rows if r.get("item_id"))
    exhausted = settle_exhausted(chain, grading.graded, data, grading.cited, carried_before)
    # D24: the sources the planner recalled go first, inside the same ceiling;
    # the uncited ones fill what is left.
    recalled_src = recalled_sources(recalled)
    recalled_ids = {s.ref_id for s in recalled_src}
    carried, qualified = select_carried(
        chain, grading.graded, data, grading.cited,
        ceiling=max(0, CEILING - len(recalled_src)), carried_before=carried_before,
    )
    carried = recalled_src + [c for c in carried if c.ref_id not in recalled_ids]
    # Drafts (owner 2026-12-15): a stored URA's ``reg_status`` is "" for a draft,
    # so its status is read again; the aggregator then gets ``<status>``.
    drafts = refresh_draft_status(supabase, [c.result for c in carried])

    # وضع السرية: titles, report bodies and sub-query texts are stored REAL and
    # all of them reach an LLM. Encoded here at assembly; the new fakes are
    # persisted before anything reads them, as _load_prior_search_summaries does.
    from backend.app.services.masking_service import (
        active_codec,
        encode_active,
        persist_new_mappings,
    )

    for ref in chain.reports:
        ref.title = encode_active(ref.title)
    for g in grading.graded:
        g.text = encode_active(g.text)
    # D26: each report the aggregator reads names the recalled sources it cited;
    # the aggregator sees them as those sources' [n] (prompts._render_completion).
    by_report = cited_by_report((r.item_id for r in chain.picked), data.content, data.refs)
    prior_reports: list[dict] = []
    for ref in chain.picked:
        body = strip_refs(data.content.get(ref.item_id))
        if body:
            cited = by_report.get(ref.item_id, set())
            prior_reports.append({
                "alias": ref.alias, "title": ref.title, "body_md": encode_active(body),
                "cites": [s.ref_id for s in recalled_src if s.ref_id in cited],
            })
    held = [r for r in recalled if r.ref_id in recalled_ids]
    # D26: the expanders read each recalled source in full — a draft with its line.
    held_texts = [
        (r, encode_active(with_draft_line(recalled_text(r), drafts.get(r.ref_id, ""))))
        for r in held
    ]
    codec = active_codec()
    if codec is not None:
        persist_new_mappings(supabase, user_id, codec)

    ordered = display_order(grading.graded, chain)
    # One body per expander: each sees only the sub-queries of its own side.
    reg_side, case_side = split_sides(ordered)
    groups = Counter(g.group for g in grading.graded)
    metadata = {
        "chain": [r.alias for r in chain.reports],
        "chain_item_ids": [r.item_id for r in chain.reports],
        "graded": {"g1": groups["G1"], "g2": groups["G2"], "g3": groups["G3"]},
        # G3 sub-queries counted as sufficient (inside the g2 count): every
        # uncited source they kept was carried once already (D22).
        "exhausted": exhausted,
        "skipped": dict(grading.skipped),
        "carried": [
            {
                "ref_id": c.ref_id,
                "origin_item_id": c.origin_item_id,
                "origin_sub_query_index": c.origin_sub_query_index,
                **({"recalled": True} if c.ref_id in recalled_ids else {}),
            }
            for c in carried
        ],
        # The planner's ids («WI-2·3») whose source went in (D24).
        "recalled": [r.id for r in recalled if r.ref_id in recalled_ids],
        "carry_candidates": qualified,
        "ceiling_hit": qualified > CEILING,
        "expander_lines": {
            "reg": min(len(reg_side), EXPANDER_LINE_CAP),
            "case": min(len(case_side), EXPANDER_LINE_CAP),
        },
    }
    logger.info(
        "supplementary: chain=%s graded=%s exhausted=%d recalled=%d carried=%d/%d expander_lines=%s",
        metadata["chain"], metadata["graded"], exhausted, len(recalled_src), len(carried),
        qualified, metadata["expander_lines"],
    )
    return CompletionBundle(
        picked=chain.picked,
        chain=chain.reports,
        graded=grading.graded,
        carried=carried,
        prior_reports=prior_reports,
        expander_body_reg_md=expander_body(
            focus_md, reg_side,
            recalled=[(r.alias, r.title, t) for r, t in held_texts if r.domain not in CASE_DOMAINS],
        ),
        expander_body_case_md=expander_body(
            focus_md, case_side,
            recalled=[(r.alias, r.title, t) for r, t in held_texts if r.domain in CASE_DOMAINS],
        ),
        metadata=metadata,
        focus_md=focus_md or None,
    )


def build_bundle(
    supabase: Any,
    *,
    user_id: str,
    conversation_id: str,
    picked_item_ids: list[str],
    focus_md: str | None,
    recalled: list[RecallRef] | None = None,
) -> CompletionBundle | None:
    """The completion bundle for ``picked_item_ids`` (at most :data:`MAX_PICKED`).

    ``recalled`` — the earlier reports' cited sources the planner named
    (``recall_refs``, settled by the runner): they go into the search first,
    inside the carry ceiling (D24).

    Sync (the supabase client is). ``None`` when no picked id is a live report
    of this user's conversation, and on ANY error — logged; the caller then runs
    an ordinary search.
    """
    if not (supabase and user_id and conversation_id and picked_item_ids):
        return None
    try:
        return _build(
            supabase, str(user_id), str(conversation_id), list(picked_item_ids), focus_md,
            list(recalled or []),
        )
    except Exception as exc:  # noqa: BLE001 — a completion is never worth a failed turn
        logger.warning(
            "supplementary: bundle not built — ordinary search (%s: %s)",
            type(exc).__name__, exc,
        )
        return None


__all__ = [
    "CEILING",
    "CHAIN_WINDOW",
    "EXPANDER_LINE_CAP",
    "MAX_PICKED",
    "MAX_SUBQUERY_CHARS",
    "CarriedSource",
    "CompletionBundle",
    "GradedSubQuery",
    "OpenPoint",
    "RecallRef",
    "ReportRef",
    "build_bundle",
    "inject_carried",
    "load_open_points",
    "load_prior_refs",
    "parse_ref_id",
    "render_cited_refs",
    "render_focus",
    "render_open_points",
    "strip_refs",
]
