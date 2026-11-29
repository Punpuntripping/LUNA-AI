"""Loader for the writer_planner's per-turn dynamic instructions.

Returns a list of ``ArtifactSummaryView`` rows — the planner's signal set for
triaging which workspace_items belong in the WriterPackage. Per the core
invariant in `.claude/plans/writer_planner.md`, the planner LLM works from
**summaries only**, never raw ``content_md``. This loader enforces that by
selecting exactly:

    item_id, kind, title, summary, word_count, created_at

…and intentionally NOT selecting ``content_md``. Any caller that needs raw
content goes through ``item_analyzer`` (verdict path) or, on the bypass
path, fetches ``content_md`` from the runner just before assembling the
WriterPackage — never inside the planner's prompt context.

The returned shape is a plain dataclass so callers can render it into a
Pydantic AI dynamic instruction without serialization overhead and so unit
tests can construct fixture rows without round-tripping through Supabase.

This loader never raises into agent code: any DB error returns ``[]`` and
logs a warning. The planner's prompt covers the empty-conversation path
(it just emits a final PlannerDecision based on attached_items alone).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from shared.files import store as files_store
from shared.workspace.merge_family import listing_lines, load_family_lines, with_family_line

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ArtifactSummaryView:
    """One workspace_item rendered into the planner's dynamic instructions.

    Mirrors the columns the planner is allowed to read. Frozen so it round-trips
    safely as a dependency snapshot across pause/resume.

    Migration 052 / agent communication protocol: ``wi_seq`` is the
    conversation-scoped integer alias behind ``WI-{wi_seq}``. The planner's
    prompts render this label and emit it in ``selected_wis`` /
    ``role_assignments`` instead of raw UUIDs. ``None`` for legacy /
    pre-migration rows; those items are skipped from the alias-bearing
    prompt surface (the resolver can't reach them anyway).
    """

    item_id: str
    kind: str
    title: str
    summary: str
    word_count: int
    created_at: str  # ISO timestamp; used only for ordering in dynamic instructions
    wi_seq: int | None = None
    # Attachments only: what the document is (judgment, contract, …) —
    # ``metadata.doc_type`` from the attachment summarizer. "" = unknown.
    doc_type: str = ""

    def is_summary_thin(self, min_chars: int = 40) -> bool:
        """True when the summary is missing or too short to triage from.

        The planner's prompt is instructed to invoke ``analyze_items`` on
        thin-summary WIs (see § Stage 1 protocol — examine before asking).
        Keeping the threshold conservative (40 chars) avoids over-triggering
        the analyzer on lightly-summarized rows.
        """
        return not self.summary or len(self.summary.strip()) < min_chars


async def load_writer_planner_context(
    supabase: Any,
    user_id: str,
    conversation_id: str,
    *,
    limit: int = 50,
) -> list[ArtifactSummaryView]:
    """Load conversation-scope workspace_items as summary-only views.

    Returns rows newest-first, capped at ``limit`` so the planner's dynamic
    instructions stay bounded even on long conversations. The cap is
    intentionally generous — 50 rows × ~200-token-summary ≈ 10k tokens, well
    within tier_1 context budgets — but configurable for tests / future
    history-processor experiments.

    Args:
        supabase: Sync Supabase client (async-context per project pattern).
        user_id: Owning user (RLS already filters, but we pass for clarity).
        conversation_id: The conversation whose workspace items the planner
            should triage. Cross-conversation context is NOT loaded — the
            router already pre-selects items for the turn via
            ``MajorAgentInput.attached_items``.
        limit: Max rows to return (newest first). Defaults to 50.

    Returns:
        List of ``ArtifactSummaryView`` (newest first). Empty on DB error
        or empty conversation — never raises.
    """
    # Files in their own table (my_files_phase2.md §C4). subtype + children mark
    # a merged «بحث شامل» answer and its reports (shared/workspace/merge_family.py).
    columns = files_store.with_file_id(
        "item_id, kind, title, summary, word_count, created_at, wi_seq, "
        "doc_type:metadata->>doc_type, subtype:metadata->>subtype, "
        "children:metadata->children",
        user_id=user_id, supabase=supabase,
    )
    try:
        result = (
            supabase
            .table("workspace_items")
            .select(columns)
            .eq("conversation_id", conversation_id)
            .is_("deleted_at", None)
            .order("created_at", desc=True)
            .limit(max(int(limit), 1))
            .execute()
        )
    except Exception as exc:
        logger.warning(
            "writer_planner_context: load failed for conv=%s user=%s (%s) → []",
            conversation_id, user_id, exc,
        )
        return []

    rows = getattr(result, "data", None) or []
    rows = files_store.overlay_files(supabase, rows, user_id=user_id)
    # The system line (the «بحث شامل» relation, the files a report cited) goes
    # FIRST in the summary, so the planner's 500-char cut keeps it. Under the
    # limit these rows are every live item of the conversation, so they resolve
    # every family; at the limit a report may be cut off, so read the families on
    # their own. Either way one more read finds the listed reports' cited files.
    if len(rows) < max(int(limit), 1):
        lines = listing_lines(
            supabase, rows, user_id=user_id, conversation_id=conversation_id, complete=True,
        )
    else:
        lines = load_family_lines(
            supabase, user_id=user_id, conversation_id=conversation_id,
            report_ids=[
                str(r.get("item_id")) for r in rows
                if isinstance(r, dict) and r.get("item_id") and r.get("kind") == "agent_search"
            ],
        )
    views: list[ArtifactSummaryView] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            raw_wi_seq = row.get("wi_seq")
            wi_seq: int | None
            try:
                wi_seq = int(raw_wi_seq) if raw_wi_seq is not None else None
            except (TypeError, ValueError):
                wi_seq = None
            views.append(
                ArtifactSummaryView(
                    item_id=str(row["item_id"]),
                    kind=str(row.get("kind") or ""),
                    title=str(row.get("title") or ""),
                    summary=with_family_line(
                        row.get("summary"), lines.get(str(row["item_id"]))
                    ),
                    word_count=int(row.get("word_count") or 0),
                    created_at=str(row.get("created_at") or ""),
                    wi_seq=wi_seq,
                    doc_type=str(row.get("doc_type") or ""),
                )
            )
        except (KeyError, ValueError, TypeError) as exc:
            logger.debug(
                "writer_planner_context: skip malformed row item_id=%r (%s)",
                row.get("item_id"), exc,
            )
            continue
    return views


@dataclass(frozen=True)
class UserTemplateTitle:
    """One قوالبي (user_templates) row as the planner sees it — title only.

    The planner reads these passively from its ``<my_templates>`` context block
    and picks one by its ``TPL-{n}`` alias. The body (``content_md``) is NOT
    loaded here — the runner fetches it only after the planner commits to a
    ``chosen_template`` (same summary-only discipline as workspace items).
    """

    template_id: str
    title: str
    # 'user' = قالب خاص (user_templates row); 'system' = قالب عام (repo file,
    # agents/writer/system_templates.py). subtype/court come from a system
    # template's front-matter; user rows carry neither.
    scope: str = "user"
    subtype: str | None = None
    court: str | None = None


async def load_user_template_titles(
    supabase: Any,
    user_id: str,
    *,
    limit: int = 50,
) -> list[UserTemplateTitle]:
    """Load the user's active قوالبي template titles (newest-updated first).

    Scoped to ``user_templates.user_id = user_id`` (the internal users.user_id —
    the same value the planner carries on ``deps.user_id``). Titles only; the
    body is fetched later by the runner for the one template the planner picks.

    Capped at ``limit`` (default 50) so the planner's context stays bounded even
    for users with large libraries. Never raises — any DB error returns ``[]``.
    """
    try:
        result = (
            supabase
            .table("user_templates")
            .select("template_id, title")
            .eq("user_id", user_id)
            .is_("deleted_at", None)
            .neq("content_md", "")  # blank قوالب are noise to the planner
            .order("updated_at", desc=True)
            .limit(max(int(limit), 1))
            .execute()
        )
    except Exception as exc:
        logger.warning(
            "writer_planner_context: load_user_template_titles failed for "
            "user=%s (%s) → []",
            user_id, exc,
        )
        return []

    rows = getattr(result, "data", None) or []
    out: list[UserTemplateTitle] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        tid = row.get("template_id")
        if tid is None:
            continue
        out.append(
            UserTemplateTitle(template_id=str(tid), title=str(row.get("title") or ""))
        )
    return out


async def load_template_catalog(
    supabase: Any,
    user_id: str,
) -> list[UserTemplateTitle]:
    """Everything the writer planner may draft FROM: the user's own قوالب first,
    then the system templates this user has not hidden. Never raises."""
    from agents.writer.system_templates import visible_system_templates

    own = await load_user_template_titles(supabase, user_id)
    try:
        system = visible_system_templates(supabase, user_id)
    except Exception as exc:  # noqa: BLE001 — a broken file must not kill the turn
        logger.warning("writer_planner_context: system templates load failed (%s)", exc)
        system = []
    return own + [
        UserTemplateTitle(
            template_id=t.template_id,
            title=t.title,
            scope="system",
            subtype=t.subtype,
            court=t.court,
        )
        for t in system
    ]


__all__ = [
    "ArtifactSummaryView",
    "load_writer_planner_context",
    "UserTemplateTitle",
    "load_user_template_titles",
    "load_template_catalog",
]
