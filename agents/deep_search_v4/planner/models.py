"""Pydantic schemas for the deep-search v4 Planner agent (planner-driven loop).

The planner is a **two-phase** agent:

- **Phase 1 — decide.** ``planner_decider`` emits a :class:`PlannerDecision`:
  one of three retrieval *modes*, an optional ``support`` flag (modes 1–2),
  a logged rationale, AND the comprehension outputs: ``planner_brief`` (novel
  factual context the planner discovered that isn't already carried by the
  query or other context blocks), ``context_labels`` (which context blocks
  flow to the expanders + aggregator) and ``case_full_text_wis`` /
  ``reg_full_text_wis`` (which forwarded case documents each executor reads in
  full — the documents themselves travel on their own; see
  ``shared/case_documents.py``). The decider may instead pause via the
  ``ask_user`` deferred tool when the query is too vague to plan, when the
  parties / intent are unclear, or to reflect its understanding back for
  confirmation on a situation told at length.
  Sectors moved out in Wave B (2026-05-24): the dedicated
  :mod:`~agents.deep_search_v4.sector_picker` agent runs in parallel with the
  executors and emits a 2–7 sector AND-filter. The picker has visibility
  into per-sector example regulations (see ``sector_picker/prompts.py``)
  which the decider's flat 38-name list never did — diagnosed in conv
  ``faa3b71e``.
- **Phase 3 — respond.** ``planner_responder`` emits a :class:`PlannerResponse`:
  the user-facing Arabic chat summary, 0–3 clickable ``next_steps`` chips, AND
  the Phase E publish gate fields (``build_artifact`` + ``referenced_item_id``)
  the orchestrator branches on to decide whether to publish a new
  ``workspace_item`` or point at a prior one.

Phase 2 (retrieval) runs as plain Python between the two — no schema here.

The per-mode numeric profile (expander caps, result budgets, aggregator prompt
key) is derived from :class:`PlannerDecision` in :mod:`.apply` —
``build_retrieval_config`` — so the LLM never picks numbers.

:class:`PriorSearchSummary` is the comprehension surface the orchestrator
hydrates from prior ``kind='agent_search'`` workspace items: ``title``,
``describe_query`` (the original task description), ``summary`` (Window D's
``artifact_summarizer`` output — may be empty when the async trigger has not
yet completed), and ``confidence``. The planner reads this list to reason about
"is this question already covered by a prior task in this conversation?".

This module is **pure** — it imports only ``pydantic``, never ``pydantic_ai``
or any executor package, so the model tier of the test suite runs without the
agent runtime installed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator
from pydantic.json_schema import SkipJsonSchema

from agents.models import MAX_NEXT_STEPS, NextStep


# The three retrieval modes. ``reg_compliance_led`` is the default for ordinary questions.
# The reg executor now spans the statutory ground AND the compliance/services
# ground (regulations, appendixes, circulars, e-government services) under the
# unified ``search_topics`` corpus, so the old ``compliance_led`` mode is gone.
Mode = Literal["case_led", "reg_compliance_led", "full"]

# Forward-compat seam: what the planner suggests the user do next. Each literal
# (except "none"/"writer") maps to a future planner tool — see
# PLANNER_TOOL_MIGRATION_PLAN.md.
#
# Phase E note (§3.4a / §9 O4): the ``suggested_action`` FIELD has been dropped
# from :class:`PlannerResponse` — the new ``build_artifact`` + ``referenced_item_id``
# fields cover the machine-readable routing the enum used to encode, and the
# responder's chat_summary conveys the next-step intent in prose. The Literal
# alias itself stays defined here per the redesign spec — it remains the source
# of truth for any downstream consumer cleanup that still references the type
# (logger payload migration, dashboard schemas), and is scheduled for deletion
# in a follow-up wave once that cleanup is verified.
SuggestedAction = Literal["internet", "cross_executor", "writer", "none"]


class PlannerDecision(BaseModel):
    """Phase-1 output — the retrieval plan.

    Emitted by ``planner_decider``. A single mode choice drives everything:
    executor set, caps, aggregator prompt. The apply step
    (``build_retrieval_config``) expands it into a concrete ``RetrievalConfig``.
    """

    mode: Mode = Field(
        ...,
        description=(
            "Exactly one retrieval mode. 'reg_compliance_led' is the default for ordinary "
            "legal questions — the regulatory executor now covers both the "
            "statutory rule AND the procedural/e-government side (services, "
            "forms, circulars); 'case_led' when the lawyer asks about a specific "
            "precedent or an open case; 'full' when the query genuinely needs "
            "the regulatory/procedural rule and the case law together."
        ),
    )
    support: bool = Field(
        default=False,
        description=(
            "When True, modes 1–2 also run their support executor (case_led + "
            "reg_compliance, reg_compliance_led + cases). Ignored when mode == 'full' — 'full' has no "
            "support role."
        ),
    )
    # NOTE: there is no ``query_restatement`` field any more (owner decision
    # 2026-11-05). The planner does not reword the user's message: the search
    # runs on the message exactly as the user wrote it, and after an
    # ``ask_user`` pause on the original message plus the question and the
    # reply, verbatim (``compose_resumed_query``). Ambiguity is the planner's
    # to ask about, never to resolve by rewording.
    rationale: str = Field(
        ...,
        description="Short Arabic justification for the mode + support choice (logged).",
    )
    aborted: bool = Field(
        default=False,
        description=(
            "The hand-back to the router. On a fresh dispatch: the request is "
            "too general to search (a broad topic or theme with no legal "
            "question in it) — the router explores it with the user instead; "
            "write handback_note. After an ask_user deferral: the reply is not "
            "something this run can plan on — it answers nothing, or it is a "
            "DIFFERENT request (a lookup, a drafting ask, an app question), and "
            "the router re-routes it. Either way phases 2-3 do not run."
        ),
    )
    handback_note: str = Field(
        default="",
        description=(
            "With aborted on a fresh dispatch: one or two Arabic sentences for "
            "the router — what the user is asking for, and what is missing "
            "before it can be searched (the angle, the facts, the purpose). "
            "Empty otherwise."
        ),
    )
    request_quotes: list[str] = Field(
        default_factory=list,
        description=(
            "Only when the user's latest message cannot be searched on its own "
            "because its request lives in earlier messages («نعم» to a proposal "
            "to search, «تفضل», an answer to the router's question, a chip "
            "accepted by typing): the passages of earlier messages that carry "
            "the request, each copied character for character — the original "
            "request, the question or proposal the message answers. They go "
            "down to the search before the latest message, word for word. "
            "Empty (the default) when the latest message stands on its own. "
            "Never your own words: a passage not found verbatim is rejected."
        ),
    )
    already_covered: bool = Field(
        default=False,
        description=(
            "True when <prior_searches> or <attached_items> already answer this "
            "message, so no search should run. Never true when the user asks to "
            "search or repeat a search, or when <prior_coverage> is present."
        ),
    )
    planner_brief: str = Field(
        default="",
        description=(
            "Novel factual context the planner found that is NOT already "
            "carried by the user's query or by any other context block "
            "(case_brief, prior_search_lessons). "
            "Empty is the EXPECTED default — non-empty only when the "
            "planner has genuinely new context to inject. "
            "Two channels carry text downstream on their own, so never retell "
            "them here: official texts fetched with your lookup tool (forwarded "
            "verbatim), and the forwarded case documents — attached items "
            "marked forwarded=\"true\" (summary to the executors, full text to "
            "the aggregator). For a forwarded document, the brief adds only "
            "what no single summary says — how the documents relate to each "
            "other and to the question. For every OTHER attached item (not "
            "forwarded downstream), planner_brief is the sole channel for any "
            "facts from it the search needs. "
            "Descriptive, not directive: state facts, do NOT propose angles "
            "or instruct downstream agents what to look for. The expanders "
            "and aggregator are designed to work from the raw query — the "
            "brief supplements, never steers."
        ),
    )
    case_full_text_wis: list[str] = Field(
        default_factory=list,
        description=(
            "WI-N aliases of forwarded case documents the RULINGS search must read in full "
            "(it always gets every forwarded document's summary). Empty = summaries only."
        ),
    )
    reg_full_text_wis: list[str] = Field(
        default_factory=list,
        description=(
            "WI-N aliases of forwarded case documents the REGULATIONS search must read in full "
            "(it always gets every forwarded document's summary). Empty = summaries only."
        ),
    )
    context_labels: list[str] = Field(
        default_factory=list,
        description=(
            "Opt-in forwarding for ONE block only: 'prior_search_lessons'. "
            "'case_brief' and 'planner_brief' are force-forwarded downstream "
            "whenever non-empty (see orchestrator._select_forwarded_blocks) — "
            "they need NOT be listed here, and omitting them no longer drops "
            "them. Any other label is ignored. The forwarded set flows to all "
            "executor expanders AND the aggregator (the reranker never receives "
            "context). Attachments are NOT a label — forwarded case documents "
            "travel on their own (the planner only picks their full-text "
            "readers via case_full_text_wis / reg_full_text_wis), and facts "
            "from any other attached item go via planner_brief."
        ),
    )

    # mode/support/aborted are constrained by type, and sectors moved out to
    # ``sector_picker`` in Wave B (see module docstring). The one validator below
    # is lenient on purpose: the full-text lists are optional hints, so a
    # ``null`` or a bare ``"WI-3"`` from the LLM must not cost a decider retry.
    # Which aliases actually count is decided downstream
    # (``shared/case_documents.parse_wi_aliases``).

    @field_validator("case_full_text_wis", "reg_full_text_wis", "request_quotes", mode="before")
    @classmethod
    def _coerce_alias_list(cls, v):
        if v is None:
            return []
        if isinstance(v, str):
            return [v] if v.strip() else []
        return v

    @field_validator("handback_note", mode="before")
    @classmethod
    def _coerce_note(cls, v):
        return "" if v is None else v


# «البحث التكميلي» (.claude/plans/supplementary_search.md §4.2, D5, D24).
MAX_SUPPLEMENTS = 2
MAX_COMPLETION_POINTS = 8
MAX_RECALL_REFS = 10


class SupplementaryPlannerDecision(PlannerDecision):
    # The decider is built per call, so only a flagged user's decider gets this
    # class: everyone else's output schema stays byte-identical. Same title and
    # docstring as the parent, so the output tool keeps its name and description
    # and the flagged schema is the parent's plus the two fields below. The runner
    # settles both lists in code (``runner.settle_supplements``) whatever the
    # model wrote, and fills ``supplement_item_ids`` the way ``referenced_wi``
    # fills ``referenced_item_id``.
    __doc__ = PlannerDecision.__doc__
    model_config = ConfigDict(title="PlannerDecision")

    supplements: list[str] = Field(
        default_factory=list,
        description=(
            "WI-N aliases from <prior_searches> whose ground the new information "
            "in the latest message builds on, most relevant first, at most 2. "
            "Empty (the default) = an ordinary search."
        ),
    )
    completion_points: list[str] = Field(
        default_factory=list,
        description=(
            "Ids from <open_points> (T1, R3 …) that the new information touches. "
            "Only with supplements; empty otherwise."
        ),
    )
    recall_refs: list[str] = Field(
        default_factory=list,
        description=(
            "Ids from the <cited_refs> of <prior_searches> (WI-2·3 …) whose text "
            "the new search needs in hand, at most 10. Only with supplements; "
            "empty otherwise."
        ),
    )
    supplement_item_ids: SkipJsonSchema[list[str]] = Field(default_factory=list)

    @field_validator("supplements", "completion_points", "recall_refs", mode="before")
    @classmethod
    def _coerce_id_list(cls, v):
        if v is None:
            return []
        if isinstance(v, str):
            return [v] if v.strip() else []
        return v


class PriorSearchSummary(BaseModel):
    """Comprehension surface for a prior ``kind='agent_search'`` workspace item.

    Hydrated by the orchestrator from ``workspace_items`` rows in the current
    conversation (see ``_load_prior_search_summaries`` in
    :mod:`agents.orchestrator`). The planner reads this list in its dynamic
    instructions to reason about prior tasks without opening every artifact.

    ``summary`` comes from Window D's ``artifact_summarizer`` agent
    (``workspace_items.summary`` column, written async by a Postgres trigger →
    ``/internal/summarize-workspace-item`` webhook). It MAY be empty for rows
    where the trigger hasn't run yet (race) or for pre-migration rows; the
    planner system prompt instructs the decider to fall back to just
    ``{title, describe_query, confidence}`` in that case. There is intentionally
    NO ``gaps`` field — gap analysis already lives inside the ``summary`` text
    in its «الخلاصة:» section (avoids duplication / drift).
    """

    item_id: str = Field(description="workspace_items.item_id (UUID).")
    wi_seq: int | None = Field(
        default=None,
        description=(
            "Per-conversation integer alias (migration 052). The planner XML "
            "block renders this as ``wi=\"WI-{wi_seq}\"`` so the LLM can "
            "refer to the WI without seeing the raw UUID."
        ),
    )
    title: str = Field(
        description="workspace_items.title — equals the router's task_label.",
    )
    describe_query: str = Field(
        description=(
            "workspace_items.describe_query — the router's original "
            "description of the question that produced this artifact."
        ),
    )
    summary: str = Field(
        default="",
        description=(
            "workspace_items.summary (artifact_summarizer output). "
            "MAY be empty when the trigger hasn't completed yet."
        ),
    )
    confidence: Literal["high", "medium", "low"] = Field(
        description="From workspace_items.metadata.confidence.",
    )
    created_at: str = Field(description="ISO-8601 timestamp.")
    supplements: list[str] = Field(
        default_factory=list,
        description=(
            "«البحث التكميلي» chain marker: the WI-N aliases of the earlier "
            "reports this one completed (metadata.supplements, resolved within "
            "the listed window). Filled for flagged users only; the decider "
            "renders it as supplements=\"WI-1\" on the tag."
        ),
    )


class PlannerResponse(BaseModel):
    """Phase-3 output — the user-facing chat message + publish gate.

    Emitted by ``planner_responder`` after retrieval. The planner — not the
    aggregator — writes the chat summary the user actually reads. The aggregator
    still produces the immutable ``agent_search`` artifact body separately.

    Phase E (§3.4a) adds the **publish gate**: ``build_artifact`` tells the
    orchestrator whether to publish a new ``workspace_item`` for this turn, and
    ``referenced_item_id`` (paired with ``build_artifact=False``) lets the
    orchestrator emit a ``referenced_existing_item`` SSE event pointing to a
    prior covering artifact. The legacy ``suggested_action`` enum was removed
    in Phase E (§9 O4 — promoted to decided) since these two fields cover the
    machine-readable routing it used to encode.
    """

    chat_summary_md: str = Field(
        ...,
        description=(
            "User-facing Arabic chat summary of the findings. Prose, not a "
            "report: no '[n]' citation markers, no '##' headings — those belong "
            "to the artifact, not the chat bubble."
        ),
    )
    next_steps: list[NextStep] = Field(
        default_factory=list,
        description=(
            f"0–{MAX_NEXT_STEPS} clickable next-step chips, each a different "
            "kind (narrow_search / draft / apply — never open). Clicking pastes "
            "``prompt`` into the composer. Empty list when nothing would add "
            "value. Replaces the old free-text suggestion_md "
            "(plan: next_step_suggestions.md §3.2)."
        ),
    )
    build_artifact: bool = Field(
        default=True,
        description=(
            "When False, the orchestrator skips publishing a workspace_item "
            "for this turn. Set False when (a) the aggregator returned the "
            "empty-results sentinel, or (b) a prior artifact already in this "
            "conversation covers the question. Otherwise True."
        ),
    )
    # -- LLM-emitted alias field (migration 052 / agent communication protocol)
    referenced_wi: str | None = Field(
        default=None,
        description=(
            'Alias of a prior WI that already covers the question (e.g. '
            '"WI-3"). Pair with ``build_artifact=False``. Use the WI-{n} '
            "labels rendered inside ``<prior_searches>``; never emit a raw "
            "UUID. The planner runner resolves the alias against the "
            "conversation's WI map and fills ``referenced_item_id`` with "
            "the resolved UUID."
        ),
    )
    # -- Resolver-filled UUID field ----------------------------------------
    # Populated by the planner runner from ``referenced_wi`` after the LLM
    # returns. The LLM should NOT emit this directly — the prompt instructs
    # it to use ``referenced_wi`` with a WI-{n} alias.
    referenced_item_id: str | None = Field(
        default=None,
        description=(
            "Resolved workspace_items.item_id UUID — populated by the "
            "planner output validator from referenced_wi. Do not emit "
            "directly; use referenced_wi with a WI-{n} alias instead."
        ),
    )

    # Set by the responder's output validator when invalid chips were
    # salvaged instead of retried — telemetry only (``next_steps.salvaged``).
    _next_steps_salvaged: bool = PrivateAttr(default=False)

    # ------------------------------------------------------------------
    # Validators — referenced_item_id / referenced_wi normalisation
    # ------------------------------------------------------------------

    @field_validator("referenced_item_id", "referenced_wi", mode="before")
    @classmethod
    def _coerce_none_strings(cls, v):
        """LLMs sometimes serialize None as the literal string 'None' or 'null'.

        Coerce those (and empty/whitespace) to actual None so downstream code
        can rely on truthiness checks without having to second-guess the JSON
        shape the responder emitted.
        """
        if v is None:
            return None
        if isinstance(v, str):
            stripped = v.strip()
            if stripped == "" or stripped.lower() in ("none", "null"):
                return None
            return stripped
        return v


# ---------------------------------------------------------------------------
# Editorial pin — the headless publishing path (.claude/plans/blog_subjects.md §5)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PinnedPlan:
    """What a headless editorial job pins onto one deep_search run.

    ⚠ **A pinned plan ALWAYS forces the agent family; it only SOMETIMES carries
    a decision.** These are two separate things and conflating them is the easy
    mistake here. An editorial job always wants ``deep_search`` — that is not a
    judgement call, it is what the wing is for — so the orchestrator bypasses
    the router's family choice unconditionally whenever a ``PinnedPlan`` is
    present. Whether phase 1 ALSO gets skipped depends on what marketing sent:

    ==========  ==========  ====================================================
    ``mode``    ``support`` behaviour
    ==========  ==========  ====================================================
    set         set         fully pinned — :meth:`decision` returns a
                            ``PlannerDecision`` and phase 1 is skipped entirely
    set         ``None``    phase 1 runs, then ``mode`` is overlaid on its output
    ``None``    set         phase 1 runs, then ``support`` is overlaid
    ``None``    ``None``    unpinned — phase 1 runs and decides both
    ==========  ==========  ====================================================

    ⚠ ``support`` is ``bool | None``, never a plain ``bool``. A plain boolean
    cannot express "not pinned": an absent ``support`` would be
    indistinguishable from a deliberate ``support=False``, and every
    partially-pinned job would silently lose its support executor — no error, no
    log line, just a thinner article.

    ``headless`` is the other half of the contract: with no user in the loop a
    phase-1 ``ask_user`` deferral has nobody to answer it, so the runner
    converts that pause to ``_default_decision("editorial_pause_no_user")`` and
    carries on rather than stranding the run until ``catchup_stuck_jobs`` reaps
    it. The ``ask_user`` tool is deliberately NOT stripped from the decider —
    ``prompts.py`` instructs it to use the tool in at least five places, and
    removing the tool while leaving those instructions degrades the very
    decision we want.

    ``editorial`` selects the editorial aggregator prompt twin via
    ``build_retrieval_config(decision, editorial=True)``; retrieval, budgets and
    executor selection stay byte-identical to the in-app path.

    ``cap`` is a FIFTH, orthogonal knob and does not appear in the table
    above: it never affects mode or support, so pinning it alone still runs
    phase 1 in full. It is the operator's own number — the most sub-queries
    each executor's expander may produce on this run — handed straight through
    to ``build_retrieval_config(cap=…)`` with no table in between.
    ``None`` = not pinned, and is never coerced to a number: an absent cap is a
    real answer ("each expander decides from its own prompt guidance"), so
    defaulting it would silently cap every job that never asked to be capped.

    Frozen + pure: this module imports only ``pydantic``, so the apply/models
    tier stays usable without the agent runtime installed.
    """

    mode: Mode | None = None
    support: bool | None = None
    editorial: bool = False
    headless: bool = True
    # Editorial query cap (expander_query_cap.md §6) — ORTHOGONAL to phase 1.
    # ⚠ Deliberately NOT part of ``is_fully_pinned`` / :meth:`decision` /
    # :meth:`overlay`: it says nothing about mode or support, so a job that pins
    # only the cap must still run phase 1. It is read once, in ``runner.py``,
    # and handed to ``build_retrieval_config(cap=…)``, which passes it through
    # to every included executor's expander unchanged.
    # ⚠ Never default an absent cap. ``None`` ≠ a number: coercing it would cap
    # every editorial job that never asked to be capped, with nothing in any
    # response or log to say so. No validation here either — the API router
    # earns the 400 (min 2), and a stale job row must still run.
    cap: int | None = None
    # Consumed by the ORCHESTRATOR (it forces the dispatch), not by the planner.
    agent_family: str = "deep_search"
    # Stands in for the router-emitted label, since the router never runs on a
    # pinned dispatch. Becomes the workspace item's title.
    task_label: str = ""

    @property
    def is_fully_pinned(self) -> bool:
        """True iff BOTH knobs were supplied ⇒ phase 1 can be skipped."""
        return self.mode is not None and self.support is not None

    def decision(self) -> "PlannerDecision | None":
        """The pinned ``PlannerDecision``, or ``None`` when phase 1 must run.

        The query flows downstream verbatim, as it does on every path.
        """
        if not self.is_fully_pinned:
            return None
        return PlannerDecision(
            mode=self.mode,
            support=bool(self.support),
            rationale=(
                f"editorial_pin: mode={self.mode}, support={bool(self.support)} "
                "(pinned by the editorial job; phase 1 skipped)"
            ),
        )

    def overlay(self, decision: PlannerDecision) -> PlannerDecision:
        """Overlay whatever WAS pinned onto phase 1's output.

        No-op when nothing was pinned (the unpinned row of the table) and, in
        practice, on the fully-pinned row too — there phase 1 never ran and the
        decision handed in is already the pinned one.
        """
        patch: dict = {}
        if self.mode is not None:
            patch["mode"] = self.mode
        if self.support is not None:
            patch["support"] = bool(self.support)
        if not patch:
            return decision
        overlaid = ", ".join(f"{k}={patch[k]}" for k in sorted(patch))
        patch["rationale"] = (
            f"{(decision.rationale or '').strip()} | editorial_pin overlay: {overlaid}"
        ).strip(" |")
        return decision.model_copy(update=patch)


__all__ = [
    "MAX_COMPLETION_POINTS",
    "MAX_RECALL_REFS",
    "MAX_SUPPLEMENTS",
    "Mode",
    "SuggestedAction",
    "PlannerDecision",
    "SupplementaryPlannerDecision",
    "PinnedPlan",
    "PriorSearchSummary",
    "PlannerResponse",
]
