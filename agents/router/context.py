"""Router context loader — assembles eager input context for ``run_router``.

The router needs six pieces of context every turn:

0. The user's call name — what to address them by (migration 122), so a
   direct reply can be personal rather than anonymous.


1. Case metadata + case memories (when ``case_id`` is set)
2. Workspace item summaries — compact ``(item_id, kind, title, summary)``
   dicts used to populate ``DispatchAgent.attached_item_ids``. The full
   ``content_md`` is fetched on demand via the ``unfold_workspace_item`` tool.
3. Compaction summary — full ``content_md`` of the latest ``convo_context``
   workspace item, when one exists.
4. Recent messages — strictly after ``conversations.compacted_through_message_id``
   (or all messages if the cutoff is NULL). Every row the chat shows the user is
   included, a specialist's paused question and the reply to it among them.
5. Conversation memory — the entries and the rendered block. Empty while the
   feature is off.

This module is the single source of truth for what the router sees per
turn. The orchestrator imports ``load_router_context`` and forwards the
resulting fields to ``run_router``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from supabase import Client as SupabaseClient

from agents.utils.conversation_memory import (
    MemoryEntry,
    encode_entries,
    load_conversation_memory,
    memory_enabled,
    render_conversation_memory,
)
from agents.utils.history import messages_to_history, provenance_item_ids
from agents.utils.reading_corrections import KEY as CORRECTIONS_KEY, with_corrections
from agents.utils.writer_lead_flags import writer_lead_on
from agents.writer.drafts import DRAFT_SELECT, draft_notes
from pydantic_ai.messages import ModelMessage
from shared.attachments.overlay import correct_rows
from shared.files import store as files_store
from shared.identity import resolve_call_name
from shared.workspace.merge_family import listing_lines, with_family_line
from shared.workspace.preview_lock import LockPolicy, is_locked, preview_cut

logger = logging.getLogger(__name__)


# --- Summary-less items: fall back to the item's own content -----------------
#
# The router's ONLY window onto a workspace item is (title, summary) — the full
# ``content_md`` is behind the ``unfold_workspace_item`` tool. So an item whose
# ``summary`` is NULL reached the model as a bare filename plus the literal
# "(لا يوجد ملخص بعد)".
#
# That is exactly the state a freshly-OCR'd SHORT attachment lands in:
# ``summarize_workspace_item`` skips the LLM below ``MIN_CONTENT_LENGTH_CHARS``
# (300) on the stated grounds that "short blurbs don't need an agent-facing
# summary — downstream agents read content_md directly". True of every
# downstream agent except the router, which never reads it. On 2026-08-27 a
# user attached a screenshot carrying their whole question (262 OCR chars),
# typed «ابحث», and the router — which had correctly waited for OCR — answered
# "what would you like me to search for?" because all it could see was
# "Screenshot ....png" (conversation 12afc227).
#
# Fix: when an item has no summary, hand the router the item's own content,
# clipped. Also covers the rarer case of a summarizer that errored out.
_SUMMARY_FALLBACK_ITEM_CHARS = 1500
# Total across all summary-less items in one conversation, so a workspace full
# of them cannot inflate the router prompt without bound (``content_md`` is
# user-supplied and runs to 200k chars). Spent newest-first: the item the
# current turn is about is the one just uploaded.
_SUMMARY_FALLBACK_TOTAL_CHARS = 6000


@dataclass
class PendingFollowUp:
    """The follow-up question asked under the conversation's LAST assistant reply.

    Plan unified_responder.md §6.4 / D10: the unified responder's question is
    captured in ``messages.metadata.follow_up_question``. Derived from the rows
    ``load_router_context`` already loaded (no extra query). ``question`` is the
    REAL (stored, decoded) text — never sent to an LLM from here; the router and
    responder read it through the encoded history note instead.

    ``item_ids`` are that reply's ``artifact_ids`` (the WI(s) it produced) —
    the structural anchor ``_route`` uses to tell an answer (a dispatch that
    refines one of them) from a user who moved on.
    """

    message_id: str | None
    question: str
    item_ids: list[str] = field(default_factory=list)


def find_pending_follow_up(msg_rows: list[dict]) -> PendingFollowUp | None:
    """The :class:`PendingFollowUp` of the last non-empty assistant row, or None.

    Only the LAST assistant reply counts — a question two replies back was
    either answered or abandoned already. Empty assistant rows (this turn's own
    placeholder, orphaned placeholders) are skipped.
    """
    for row in reversed(msg_rows or []):
        if (row.get("role") or "") != "assistant":
            continue
        if not (row.get("content") or "").strip():
            continue
        meta = row.get("metadata")
        q = meta.get("follow_up_question") if isinstance(meta, dict) else None
        if not isinstance(q, str) or not q.strip():
            return None
        return PendingFollowUp(
            message_id=(str(row["message_id"]) if row.get("message_id") else None),
            question=q.strip(),
            item_ids=[str(i) for i in provenance_item_ids(row) if i],
        )
    return None


def find_pending_handoff(msg_rows: list[dict]) -> dict | None:
    """What a partial verdict saved on the last non-empty reply, encoded.

    Only the last reply counts: an offer two replies back has lapsed. Stored real,
    so it is encoded here like everything else bound for an LLM.
    """
    from backend.app.services.masking_service import encode_active

    for row in reversed(msg_rows or []):
        if (row.get("role") or "") != "assistant":
            continue
        if not (row.get("content") or "").strip():
            continue
        meta = row.get("metadata")
        handoff = meta.get("analyzer_handoff") if isinstance(meta, dict) else None
        if not isinstance(handoff, dict):
            return None
        return {
            "restatement": encode_active(str(handoff.get("restatement") or "")),
            "covered_quotes": [
                {
                    "text": encode_active(str(q.get("text") or "")),
                    "source_name": encode_active(str(q.get("source_name") or "")),
                }
                for q in handoff.get("covered_quotes") or []
                if isinstance(q, dict)
            ],
            "missing": [encode_active(str(m)) for m in handoff.get("missing") or []],
        }
    return None


@dataclass
class RouterContext:
    """Bundle returned by ``load_router_context``."""

    case_memory_md: str | None = None
    case_metadata: dict | None = None
    user_preferences: dict | None = None
    # What to call the user — their «بماذا تحب أن نناديك؟» answer, else a first
    # name derived from the registration / Google name (migration 122). None
    # when we have no usable name, in which case the router is told nothing.
    user_call_name: str | None = None
    workspace_item_summaries: list[dict] = field(default_factory=list)
    compaction_summary_md: str | None = None
    message_history: list[ModelMessage] = field(default_factory=list)
    # Unified responder follow-up capture (plan unified_responder.md §6.4):
    # the question under the last assistant reply, if any (see
    # ``find_pending_follow_up``). ``follow_up_status`` is set by
    # ``orchestrator._route`` AFTER the router decided, so the responder (which
    # receives this object verbatim) knows whether the user answered:
    # ``None`` = no pending question · ``"answered"`` · ``"unanswered"``.
    pending_follow_up: PendingFollowUp | None = None
    # What a partial verdict saved on the last reply, encoded. Used only when the
    # router says the user accepted the offer to search.
    pending_handoff: dict | None = None
    follow_up_status: str | None = None
    # Conversation memory (plan conversation_memory.md §4.7).
    # ``conversation_memory`` holds the ENCODED entries, for the router's
    # instruction; ``conversation_memory_md`` is the full block for the other
    # agents. ``orchestrator._route`` replaces both when the memory agent ends
    # before a dispatch, so the responder reads what the specialist read.
    # Both empty while the feature is off for this user.
    conversation_memory: list[MemoryEntry] = field(default_factory=list)
    conversation_memory_md: str | None = None
    # The rendered <open_points> block (shared_context.md): the threads with their
    # scores and what each report left open. Set by ``orchestrator._route``.
    open_points_md: str | None = None


def _load_case_block(
    supabase: SupabaseClient, case_id: str, user_id: str
) -> tuple[dict | None, str | None]:
    """Return (case_metadata, case_memory_md) for ``case_id`` owned by ``user_id``.

    Both the ``lawyer_cases`` lookup and the ``case_memories`` lookup are
    scoped explicitly:

    - ``lawyer_cases`` filters on ``case_id`` AND ``lawyer_user_id = user_id``
      (the column is ``lawyer_user_id`` per the schema, not ``user_id``).
    - ``case_memories`` joins via ``case_id`` (already user-scoped via the
      ``lawyer_cases`` foreign key).

    These filters are **load-bearing** (§6.4 of the redesign spec): the
    backend's Supabase client runs as ``service_role`` and bypasses RLS, so
    the explicit ``.eq("lawyer_user_id", user_id)`` is the actual scope
    enforcement — not a defense-in-depth supplement to RLS.

    ``case_memories`` stores text in ``content_ar`` / ``content_en`` (NOT a
    single ``content`` column — Luna's Arabic-first policy keeps the Arabic
    text as the primary memory body). We select both and prefer ``content_ar``
    when rendering, falling back to ``content_en`` only when ``content_ar``
    is empty.
    """
    case_metadata: dict | None = None
    try:
        case_row = (
            supabase.table("lawyer_cases")
            .select("case_name, case_type, status, parties, description")
            .eq("case_id", case_id)
            .eq("lawyer_user_id", user_id)
            .is_("deleted_at", "null")
            .maybe_single()
            .execute()
        )
        if case_row and getattr(case_row, "data", None):
            case_metadata = case_row.data
    except Exception as e:
        logger.warning("load_router_context: lawyer_cases load failed: %s", e)

    # Ownership gate — fail closed. The ``lawyer_cases`` lookup above is the
    # ONLY owner check in this function: ``case_memories`` has no user column,
    # it is user-scoped solely through its ``case_id`` foreign key. An empty
    # ``case_metadata`` means the case is not this user's, is deleted, or the
    # lookup errored — in every one of those cases the memories below must not
    # load, because they are rendered verbatim into the router's instructions
    # and into ``case_brief`` (planner → executors → aggregator).
    #
    # This is not hypothetical: ``conversations.case_id`` is writable by hand
    # (Studio), and on 2026-08-17 a production conversation carried a case
    # belonging to a different account. Without this gate that turn would have
    # rendered the other account's case memories into the prompt.
    if case_metadata is None:
        return None, None

    memories: list[dict] = []
    try:
        mem_resp = (
            supabase.table("case_memories")
            .select("content_ar, content_en")
            .eq("case_id", case_id)
            .is_("deleted_at", "null")
            .order("created_at", desc=False)
            .execute()
        )
        memories = (mem_resp.data if mem_resp and getattr(mem_resp, "data", None) else []) or []
    except Exception as e:
        logger.warning("load_router_context: case_memories load failed: %s", e)

    case_memory_md: str | None = None
    parts: list[str] = []
    if case_metadata:
        parts.append(
            "### معلومات القضية\n\n"
            f"**اسم القضية:** {case_metadata.get('case_name', '')}\n"
            f"**نوع القضية:** {case_metadata.get('case_type', '')}"
        )
    if memories:
        rendered_lines: list[str] = []
        for m in memories:
            content_ar = (m.get("content_ar") or "").strip()
            content_en = (m.get("content_en") or "").strip()
            text = content_ar or content_en
            if text:
                rendered_lines.append(f"- {text}")
        if rendered_lines:
            parts.append(
                "### الوقائع والمعلومات المحفوظة\n\n"
                + "\n".join(rendered_lines)
            )
    if parts:
        case_memory_md = "\n\n".join(parts)
    return case_metadata, case_memory_md


def _load_user_preferences(
    supabase: SupabaseClient, user_id: str
) -> dict | None:
    try:
        prefs_row = (
            supabase.table("user_preferences")
            .select("preferences")
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        if prefs_row and getattr(prefs_row, "data", None):
            return prefs_row.data.get("preferences")
    except Exception as e:
        logger.warning("load_router_context: user_preferences load failed: %s", e)
    return None


def _load_user_call_name(
    supabase: SupabaseClient, user_id: str
) -> str | None:
    """Return the name the router should address this user by, or None.

    Resolution lives in :func:`shared.identity.resolve_call_name` so the
    settings dialog (via ``GET /auth/me``) and the router can never disagree
    about what the user is called.
    """
    try:
        row = (
            supabase.table("users")
            .select("preferred_name, full_name_ar")
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        if row and getattr(row, "data", None):
            return resolve_call_name(
                row.data.get("preferred_name"), row.data.get("full_name_ar")
            )
    except Exception as e:
        logger.warning("load_router_context: user name load failed: %s", e)
    return None


def _load_workspace_item_summaries(
    supabase: SupabaseClient,
    conversation_id: str,
    user_id: str,
    wi_lock_policy: LockPolicy | None = None,
) -> tuple[list[dict], str | None]:
    """Return (summaries, compaction_summary_md).

    Workspace items are filtered to exclude ``convo_context`` from the
    summaries list — that one's full ``content_md`` is returned separately
    as the compaction summary.

    The ``.eq("user_id", user_id)`` filter is **load-bearing**, exactly as in
    ``_load_case_block``: this client runs as ``service_role`` and bypasses
    RLS, so the explicit owner filter is the scope enforcement. Titles and
    summaries loaded here are rendered verbatim into the router's dynamic
    instructions, so a row belonging to another user reaching this list is a
    prompt-injection surface — not merely a data leak.

    WI preview lock (wi_preview_lock.md §6): with a ``wi_lock_policy`` the
    no-summary fallback of a LOCKED item is cut from its preview, never from
    the full body. The ``summary`` itself is kept in full — the owner accepted
    that residual leak (§9.5) for better follow-up answers.

    A merged «بحث شامل» answer and the reports it merged
    (``shared/workspace/merge_family.py``): each member's summary OPENS with its
    code-written relation line, put on last — after the no-summary fallback and
    the reading corrections — so it is the first thing the router reads. Lines
    come from the rows loaded here (every live item of the conversation, so
    every report a merged item names). The same line names the files a report
    cited — one read of its file refs, made only when the conversation has a
    report and an item it could cite. No family, no cited file = summaries
    exactly as before.
    """
    columns = (
        "item_id, wi_seq, kind, title, summary, content_md, created_at, "
        "doc_type:metadata->>doc_type, "
        f"{CORRECTIONS_KEY}:metadata->{CORRECTIONS_KEY}, "
        # The «بحث شامل» relation (merge_family.FAMILY_COLUMNS, minus the two
        # columns already above).
        "subtype:metadata->>subtype, children:metadata->children"
    )
    if wi_lock_policy is not None:
        # What the lock decides on; selected only when it can bite.
        columns += ", created_by, created_while_paid, metadata"
    # Drafts as threads (writer_lead_drafts.md §3.8): the columns exist, and are
    # read, only while the feature is on for this user.
    drafts_on = writer_lead_on()
    if drafts_on:
        columns += DRAFT_SELECT
    # Files in their own table (my_files_phase2.md §C4): an attachment's title,
    # summary, text and type come from user_files when the read switch is on.
    columns = files_store.with_file_id(columns, user_id=user_id, supabase=supabase)
    try:
        resp = (
            supabase.table("workspace_items")
            .select(columns)
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .is_("deleted_at", "null")
            .order("created_at", desc=False)
            .execute()
        )
        rows = (resp.data if resp and getattr(resp, "data", None) else []) or []
        rows = files_store.overlay_files(supabase, rows, user_id=user_id)
    except Exception as e:
        logger.warning(
            "load_router_context: workspace_items load failed for %s: %s",
            conversation_id, e,
        )
        return [], None
    # The user's text fixes (attachment_agent.md §3.3) on the only attachment text
    # the router reads here — the no-summary fallback — BEFORE its 1,500 / 6,000 cut.
    # Read only for attachments with no summary; none / a failed read = the rows as is.
    rows = correct_rows(
        supabase, rows, user_id=user_id,
        where=lambda r: not (r.get("summary") or "").strip(),
    )

    summaries: list[dict] = []
    compaction_summary_md: str | None = None
    latest_compaction_at: str = ""

    for row in rows:
        kind = row.get("kind") or ""
        if kind == "convo_context":
            created = row.get("created_at") or ""
            # Pick the most recent convo_context item by created_at.
            if created >= latest_compaction_at:
                latest_compaction_at = created
                compaction_summary_md = row.get("content_md") or None
            continue
        summaries.append({
            "item_id": row.get("item_id"),
            # Migration 052: wi_seq is the per-conversation integer alias
            # ("WI-{wi_seq}") the router LLM emits in target_wi/attached_wis.
            "wi_seq": row.get("wi_seq"),
            "kind": kind or "agent_search",
            "title": row.get("title") or "",
            "summary": row.get("summary"),  # may be NULL — filled below
            # Attachments only: what the document is (judgment, contract, …),
            # set by the attachment summarizer. A closed label, so not masked.
            "doc_type": row.get("doc_type") or "",
            # Carried only so the fallback pass below can read it; dropped
            # again before the dict leaves this function. A preview-locked
            # item carries its preview, so the fallback cannot show more of
            # it than the user sees.
            "_content_md": (
                preview_cut(row.get("content_md")).visible
                if is_locked(row, wi_lock_policy)
                else row.get("content_md") or ""
            ),
            "_preview_locked": is_locked(row, wi_lock_policy),
            "_corrections": row.get(CORRECTIONS_KEY),
        })

    notes = draft_notes(rows) if drafts_on else {}
    for s in summaries:
        note = notes.get(str(s.get("item_id") or ""))
        if note is not None and not note.latest:
            s["summary"] = note.text  # before the fallback: an earlier draft's text never fills in
    _apply_summary_fallback(summaries)
    for s in summaries:
        note = notes.get(str(s.get("item_id") or ""))
        if note is not None and note.latest and s.get("summary"):
            s["summary"] = f"{note.text} {s['summary']}"
    family = _family_lines_of(supabase, rows, user_id=user_id, conversation_id=conversation_id)
    for s in summaries:
        s.pop("_content_md", None)
        s.pop("_preview_locked", None)
        # A report's saved reading corrections follow its summary, so the router
        # does not answer from a sentence a full text showed wrong.
        corrections = s.pop("_corrections", None)
        if corrections:
            s["summary"] = with_corrections(s.get("summary") or "", corrections) or s.get("summary")
        # «بحث شامل» / cited files: the system line goes FIRST, over whatever the
        # summary is now (an LLM digest, the content fallback, corrections and all).
        line = family.get(str(s.get("item_id") or ""))
        if line:
            s["summary"] = with_family_line(s.get("summary"), line)
    return summaries, compaction_summary_md


def _family_lines_of(
    supabase: SupabaseClient, rows: list[dict], *, user_id: str, conversation_id: str,
) -> dict[str, str]:
    """``{item_id: system line}`` — the «بحث شامل» relation and the cited files —
    for the loaded rows (every live item of the conversation), ``{}`` on anything odd.

    A system line is never worth a failed turn: any error means no lines.
    """
    try:
        return listing_lines(
            supabase, rows, user_id=user_id, conversation_id=conversation_id, complete=True,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("load_router_context: «بحث شامل» relation skipped: %s", e)
        return {}


def _apply_summary_fallback(summaries: list[dict]) -> None:
    """Fill a NULL ``summary`` with the item's own content, clipped. In place.

    See ``_SUMMARY_FALLBACK_ITEM_CHARS`` for why this exists. Items that DO
    have a summary are untouched; so are items with neither summary nor content
    (a failed OCR, say) — those keep the renderer's "(لا يوجد ملخص بعد)".

    ``summary_is_content`` tells the renderer to label the text as the item's
    body rather than a digest, and ``summary_truncated`` says the router must
    unfold to see the rest. Budget is spent newest-first (``summaries`` arrives
    ordered created_at ASC) because the item the current turn is about is the
    one just added.
    """
    budget = _SUMMARY_FALLBACK_TOTAL_CHARS
    for item in reversed(summaries):
        if (item.get("summary") or "").strip():
            continue
        body = (item.get("_content_md") or "").strip()
        if not body or budget <= 0:
            continue
        allowance = min(_SUMMARY_FALLBACK_ITEM_CHARS, budget)
        # A preview-locked item's body is already only its visible part, so it
        # is never "the whole text" whatever its length.
        truncated = len(body) > allowance or bool(item.get("_preview_locked"))
        if truncated:
            body = body[:allowance].rstrip()
        budget -= len(body)
        item["summary"] = body
        item["summary_is_content"] = True
        item["summary_truncated"] = truncated


def _load_messages_after_cutoff(
    supabase: SupabaseClient, conversation_id: str
) -> list[dict]:
    """Load every conversation message strictly after the compaction cutoff.

    No row is dropped by kind: the router sees what the chat shows the user.
    """
    cutoff_message_id: str | None = None
    try:
        conv = (
            supabase.table("conversations")
            .select("compacted_through_message_id")
            .eq("conversation_id", conversation_id)
            .maybe_single()
            .execute()
        )
        if conv and getattr(conv, "data", None):
            cutoff_message_id = conv.data.get("compacted_through_message_id")
    except Exception as e:
        logger.warning(
            "load_router_context: conversations.compacted_through_message_id "
            "lookup failed: %s",
            e,
        )

    cutoff_created_at: str | None = None
    if cutoff_message_id:
        try:
            cutoff_row = (
                supabase.table("messages")
                .select("created_at")
                .eq("message_id", cutoff_message_id)
                .maybe_single()
                .execute()
            )
            if cutoff_row and getattr(cutoff_row, "data", None):
                cutoff_created_at = cutoff_row.data.get("created_at")
        except Exception as e:
            logger.warning(
                "load_router_context: cutoff message lookup failed: %s", e
            )

    try:
        q = (
            supabase.table("messages")
            .select("message_id, role, content, metadata, artifact_ids, referenced_item_ids, created_at")
            .eq("conversation_id", conversation_id)
        )
        if cutoff_created_at:
            q = q.gt("created_at", cutoff_created_at)
        msg_rows = (q.order("created_at", desc=False).execute()).data or []
    except Exception as e:
        logger.warning("load_router_context: messages load failed: %s", e)
        return []

    _attach_message_attachments(supabase, msg_rows)
    return msg_rows


def _attach_message_attachments(
    supabase: SupabaseClient, msg_rows: list[dict]
) -> None:
    """Annotate USER message rows with ``attached_wi_ids`` (in place).

    One batched ``message_attachments`` query for the whole window. The ids
    feed :func:`agents.utils.history.build_user_attachment_tag` inside
    ``messages_to_history`` so the router's history marks which workspace
    items (uploaded files / attached blogs) rode which user message — the
    user-turn twin of the assistant provenance tag. Best-effort: any failure
    leaves the rows untagged rather than dropping history.
    """
    user_msg_ids = [
        str(r["message_id"])
        for r in msg_rows
        if r.get("message_id") and (r.get("role") or "") == "user"
    ]
    if not user_msg_ids:
        return
    try:
        att_resp = (
            supabase.table("message_attachments")
            .select("message_id, document_id")
            .in_("message_id", user_msg_ids)
            .execute()
        )
        att_rows = (getattr(att_resp, "data", None) or [])
    except Exception as e:
        logger.warning(
            "load_router_context: message_attachments load failed: %s", e
        )
        return
    by_message: dict[str, list[str]] = {}
    for att in att_rows:
        mid, did = att.get("message_id"), att.get("document_id")
        if mid and did:
            by_message.setdefault(str(mid), []).append(str(did))
    if not by_message:
        return
    for row in msg_rows:
        ids = by_message.get(str(row.get("message_id") or ""))
        if ids:
            row["attached_wi_ids"] = ids


def load_router_context(
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    wi_lock_policy: LockPolicy | None = None,
) -> RouterContext:
    """Eagerly load everything the router needs for one turn.

    Pure data assembly — no LLM calls. Safe to call from the orchestrator
    just before ``run_router``. ``wi_lock_policy`` (resolved in ``_route``)
    only changes the no-summary fallback of preview-locked items.
    """
    case_metadata: dict | None = None
    case_memory_md: str | None = None
    if case_id:
        case_metadata, case_memory_md = _load_case_block(supabase, case_id, user_id)

    user_preferences = _load_user_preferences(supabase, user_id)
    user_call_name = _load_user_call_name(supabase, user_id)

    workspace_item_summaries, compaction_summary_md = _load_workspace_item_summaries(
        supabase, conversation_id, user_id, wi_lock_policy
    )

    msg_rows = _load_messages_after_cutoff(supabase, conversation_id)
    # Provenance map (item_id → (wi_seq, kind)) so messages_to_history can tag
    # each assistant turn with which agent produced it + which WI it created.
    # Built from the already-loaded summaries — no extra DB hit. Lets the router
    # route a follow-up ("elaborate that letter") back to the SAME family with
    # target_wi instead of mis-firing a fresh deep_search.
    #
    # Built from the REAL titles BEFORE the masking encode below — its title
    # rides the assistant-turn provenance tag through messages_to_history, which
    # applies its own encode (double-encode would be idempotent, but keeping the
    # source real means a single, clean encode of the assembled tag).
    wi_provenance: dict[str, tuple[int | None, str, str]] = {
        str(s["item_id"]): (s.get("wi_seq"), s.get("kind") or "", s.get("title") or "")
        for s in workspace_item_summaries
        if s.get("item_id")
    }
    message_history = messages_to_history(msg_rows, wi_provenance)

    # وضع السرية: the eager surfaces the router LLM reads DIRECTLY in its dynamic
    # instructions — workspace-item summaries + titles (inject_workspace_summaries),
    # the case memory block (inject_case_context), and the conversation-compaction
    # summary (inject_compaction_summary) — are stored REAL (store-real invariant)
    # and would otherwise reach the model raw. Encode them here at assembly; the
    # item_id / wi_seq handles are untouched so the alias resolver still works.
    # New fakes minted here are persisted by the caller (``_route``) BEFORE the
    # router LLM consumes them (same pattern as messages_to_history). Passthrough
    # when masking is disabled / no turn codec is active.
    from backend.app.services.masking_service import active_codec, encode_active

    if active_codec() is not None:
        workspace_item_summaries = [
            {
                **s,
                "title": encode_active(s.get("title") or ""),
                "summary": encode_active(s.get("summary")),
            }
            for s in workspace_item_summaries
        ]
        case_memory_md = encode_active(case_memory_md)
        compaction_summary_md = encode_active(compaction_summary_md)

    # Conversation memory (plan §4.7): stored real, encoded here, same as the
    # surfaces above. Fakes minted here go out with the caller's persist, before
    # the router reads them. No query while the feature is off for this user.
    conversation_memory: list[MemoryEntry] = []
    if memory_enabled(user_id):
        conversation_memory = encode_entries(
            load_conversation_memory(supabase, conversation_id, user_id)
        )

    return RouterContext(
        case_memory_md=case_memory_md,
        case_metadata=case_metadata,
        user_preferences=user_preferences,
        # NOT encoded by the masking codec above: وضع السرية masks identifiers
        # found INSIDE conversation content, and this is the user asking to be
        # addressed by their own name. Masking it would replace the name with a
        # fake one and the router would greet the user as somebody else.
        user_call_name=user_call_name,
        workspace_item_summaries=workspace_item_summaries,
        compaction_summary_md=compaction_summary_md,
        message_history=message_history,
        pending_follow_up=find_pending_follow_up(msg_rows),
        pending_handoff=find_pending_handoff(msg_rows),
        conversation_memory=conversation_memory,
        conversation_memory_md=render_conversation_memory(conversation_memory),
    )


__all__ = [
    "PendingFollowUp",
    "RouterContext",
    "find_pending_follow_up",
    "find_pending_handoff",
    "load_router_context",
]
