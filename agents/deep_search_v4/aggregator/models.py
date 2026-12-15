"""Pydantic models + dataclasses for the aggregator agent.

Input/Output contract is stable across reg_search / case_search / compliance —
downstream agents only add to AggregatorInput's optional fields.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Optional, TYPE_CHECKING

from pydantic import BaseModel, Field

from agents.deep_search_v4.shared.context import ContextBlock
from agents.deep_search_v4.shared.models import RerankerQueryResult
from agents.deep_search_v4.source_viewer import SourceView
from agents.deep_search_v4.ura.schema import CrossRef

if TYPE_CHECKING:
    from agents.deep_search_v4.ura.schema import UnifiedRetrievalArtifact


# ---------------------------------------------------------------------------
# Pydantic models (LLM output + API contracts)
# ---------------------------------------------------------------------------


class Reference(BaseModel):
    """One numbered citation entry in the final reference list.

    `n` is the 1-based number used in the synthesis body as `[n]` or `[n,m]`.
    Numbers are assigned by the pre-processor (code), NOT by the LLM —
    this is the central anti-hallucination mechanism.
    """

    n: int = Field(description="1-based citation number used inline in synthesis as [n]")
    source_type: Literal[
        "article",
        "section",
        "chunk",
        "regulation",
        "gov_service",
        "form",
        "circular",
        "case",
        # simple_search (plan §6.1a). NOT "article"/"regulation" — those two are
        # already taken by the legacy pre-URA-v3.0 members above, and reusing
        # them would give the SourceView discriminated union duplicate
        # discriminator values (an IMPORT-time failure) while typechecking
        # against the wrong arm of the frontend union (a SILENT one).
        "article_full",        # one مادة, domain='articles'
        "regulation_summary",  # a whole نظام, domain='regulation_docs'
        # An official judicial principle (مبدأ قضائي), domain='principles'
        # (plan official_principles_refs.md §3.5).
        "official_principle",
    ] = Field(description='Type of source')
    regulation_title: str = Field(description="Parent regulation name (Arabic)")
    article_num: Optional[str] = Field(
        default=None,
        description="Legacy article number (pre-URA-v3.0 reranker path only)",
    )
    section_title: Optional[str] = Field(
        default=None,
        description="Legacy section path (pre-URA-v3.0 reranker path only)",
    )
    title: str = Field(description="Human-readable title (Arabic)")
    snippet: str = Field(
        default="",
        description=(
            "Short Arabic excerpt for UI hover only. Derived from the "
            "aggregator-view content (truncated). NOT the grounding source "
            "of truth -- the validator grounds against aggregator-view content."
        ),
    )
    relevance: Literal["high", "medium"] = Field(description="Upstream reranker tag")
    ref_id: str = Field(
        default="",
        description=(
            "Ref id -- reg:{chunks_v2.id} | compliance:{sha1} | case:{case_ref} "
            "| circular:{circulars.id} | article:{articles_v2.id} "
            "| regdoc:{regulations_v2.id} | principle:{official_principles.id}"
        ),
    )
    domain: Literal[
        "regulations",
        "compliance",
        "circulars",
        "cases",
        # simple_search (plan §6.1a). Each pins ONE backing table, and the
        # ref_id prefix is distinct per domain because `reg:` hard-assumes a
        # chunks_v2.id: a regulations_v2/articles_v2 uuid smuggled in under it
        # inserts cleanly and then renders a dead stub, with zero errors.
        "articles",          # articles_v2 — ONE مادة (also deep_search's Art. 40 pin)
        "regulation_docs",   # regulations_v2 — the WHOLE نظام ('regulations' is a CHUNK)
        "principles",        # official_principles — ONE مبدأ قضائي, from either executor
    ] = Field(
        default="regulations",
        description="Which executor / family produced this reference",
    )
    # -- Reference-view link/metadata fields (URA v3.0 two-view reframe) -----
    # Populated from ``URAResult.for_reference()`` -> ``ReferenceView``.
    # Display-only metadata for the citation panel / frontend.
    landing_url: str = Field(
        default="",
        description="Regulation landing URL (reg domain)",
    )
    # IN-PROCESS ONLY (``exclude=True``): never serialized, so the client
    # payload, persisted message metadata and frozen blog references are
    # unchanged. Read off the live object by the writer's reference lines
    # (``writer_planner.walkers._render_refs_md``) and the extended merger.
    status_note: str = Field(
        default="",
        exclude=True,
        description=(
            "Parent regulation's status for a writing model — the repeal line, "
            "else the draft line, else empty (shared.library.reg_status)"
        ),
    )
    doc_type: str = Field(
        default="",
        description=(
            "regulations_v2.doc_type_raw — the document's own Arabic type "
            "(لائحة / تنظيم / دليل / مواصفة قياسية / …). Drives the reference "
            "card's type chip instead of the blanket نظام label. Empty when "
            "the corpus has no determined type (reg domain)"
        ),
    )
    service_url: str = Field(
        default="",
        description="Government service URL (compliance domain)",
    )
    url: str = Field(
        default="",
        description="National-platform URL fallback for service_url (compliance domain)",
    )
    details_url: str = Field(
        default="",
        description="Court ruling details URL (cases domain)",
    )
    entity_name: str = Field(
        default="",
        description=(
            "Resolved court/entity Arabic name (cases domain); the issuing "
            "body full names joined «، » (principles domain)"
        ),
    )
    decision_line: str = Field(
        default="",
        description=(
            "Principles domain only: the decisions that issued the principle — "
            "«القرار 162/5 بتاريخ 24/3/1415هـ», several joined « · ». Latin "
            "digits. Empty for every other domain"
        ),
    )
    # -- Citation identifiers (cases domain) --------------------------------
    # NOT shown on the reference card — the card's title is the ruling's
    # SUBJECT, which is what tells two judgments apart while reading. These are
    # what «نسخ» writes instead, because a subject sentence does not LOCATE a
    # ruling: «434939 — 1443 — وزارة العدل» does. Both empty on a blog snapshot
    # frozen before they existed; the copy label falls back to the title there.
    case_number: str = Field(
        default="",
        description=(
            "cases.case_number, falling back to judgment_number — the ruling's "
            "own number, for the copied citation line (cases domain)"
        ),
    )
    hijri_year: str = Field(
        default="",
        description=(
            "Bare 4-digit Hijri year reduced from cases.date_hijri by "
            "judgment_naming.hijri_year. Empty when the row has no parseable "
            "date (3,552 of 30,531 rows) (cases domain)"
        ),
    )
    cross_refs: list[CrossRef] = Field(
        default_factory=list,
        description=(
            "Resolved cross-references — the panel's «الإحالات» list "
            "(reference-view cap). Regulations project cross_references_v2 rows "
            "directly; cases project their referenced_regulations onto the same "
            "shape via preprocessor.case_ref_to_cross_ref, so both domains "
            "render through one renderer"
        ),
    )
    source_view: SourceView | None = Field(
        default=None,
        description=(
            "Click-ready original-source payload for the user popup. "
            "Populated by the preprocessor via build_source_view()."
        ),
    )

    def render_label(self) -> str:
        """Human-readable reference label for the end-of-doc list.

        URA v3.0: reg references are chunk-shaped -- the article/section
        distinction is gone, so reg degrades to a bare ``regulation_title``.
        The legacy ``article``/``section`` types (pre-URA reranker path)
        still render the richer label.

        ``article_full`` (simple_search, plan §6.1a) renders the SAME
        «{نظام} — مادة {n}» shape as the legacy ``article``: unlike a chunk, it
        IS one مادة and knows exactly which, so degrading it to the bare نظام
        would print an end-of-document list where several distinct مواد of one
        statute are the same line. ``article_num`` is TEXT here — the corpus
        carries «1-1» / «81 مكرر» — so it is interpolated as-is, never coerced.

        ``regulation_summary`` needs no branch and must not grow one: its
        ``regulation_title`` already IS the نظام's own name (there is no parent
        above a whole document -- see ``_reference_from_regdoc_shell``), so the
        fall-through returns precisely the right label.
        """
        if self.source_type in ("article", "article_full") and self.article_num:
            return f"{self.regulation_title} — مادة {self.article_num}"
        if self.source_type == "section" and self.section_title:
            return f"{self.regulation_title} — {self.section_title}"
        if self.source_type == "official_principle":
            # «المبدأ رقم 2 — الأصول والقواعد — الهيئة القضائية العليا»: the
            # body alone (regulation_title) does not tell two principles apart.
            parts = [p for p in (self.title, self.regulation_title) if p]
            return " — ".join(parts)
        return self.regulation_title


class AggregatorLLMOutput(BaseModel):
    """Raw output expected from the LLM (before post-validation).

    The LLM receives pre-numbered references and must only:
    - write synthesis_md using `[n]` inline citations
    - list the reference numbers it actually used in `used_refs`
    - flag any gaps it noticed
    - self-rate confidence

    Chat-display summarization (the old ``chat_summary`` + ``key_findings``
    fields) was moved out of the aggregator in Wave 10 and is now produced
    by the dedicated ``artifact_summarizer`` agent on the published artifact.
    """

    synthesis_md: str = Field(
        description="Arabic markdown body with inline [n] or [n,m] citations"
    )
    used_refs: list[int] = Field(
        default_factory=list,
        description="List of reference numbers cited in synthesis_md",
    )
    gaps: list[str] = Field(
        default_factory=list,
        description="Arabic short notes on aspects the references did not cover",
    )
    confidence: Literal["high", "medium", "low"] = Field(
        description="LLM self-assessed confidence in synthesis"
    )


class FileRef(BaseModel):
    """One part of the user's own file the answer points at (aggregator_file_refs.md
    §4.4, D11–D12). Built by CODE after the run from the ``[F1·S7]`` / ``[F1]`` tags
    the aggregator wrote in ``synthesis_md`` — never part of the LLM's schema. Ids
    and positions only: the publisher reads the real titles and descriptions from
    the stored rows (§4.8). Field names follow ``workspace_item_file_refs``."""

    n: int = Field(description="Order of first mention in synthesis_md, 1-based")
    ref_id: str = Field(description='Canonical ref: "F1.S7" (a section) or "F1" (a whole document)')
    item_id: str = Field(description="The attachment's workspace_items.item_id")
    wi_seq: int = Field(description="The attachment's WI number in the conversation")
    section_seq: Optional[int] = Field(default=None, description="attachment_segments.seq; None = whole document")
    char_start: Optional[int] = Field(default=None, description="Where the section starts in the file's text")
    char_end: Optional[int] = Field(default=None, description="Where the section ends in the file's text")


class PriorReport(BaseModel):
    """An earlier report a «البحث التكميلي» turn completes (supplementary_search.md
    §8.1, D4). ``body_md`` is its ``content_md`` with the ``[n]`` marks, the file
    tags and any embedded reference section removed, so nothing in it can pass for
    a citation of this turn's ``<references>``."""

    alias: str = Field(description='The card alias the user sees, e.g. "WI-1"')
    title: str = Field(description="The report's title")
    body_md: str = Field(description="The report's full text, references stripped")
    cites: list[str] = Field(
        default_factory=list,
        description=(
            "ref_ids of the sources the planner recalled that this report cited "
            "(D26); shown on the report's tag as their [n] in this turn's references"
        ),
    )


class AggregatorOutput(BaseModel):
    """Final output returned to callers (post-validation + artifact built)."""

    synthesis_md: str = Field(description="Arabic markdown with inline [n] citations")
    references: list[Reference] = Field(
        default_factory=list,
        description="Ordered list — references[i-1].n == i",
    )
    confidence: Literal["high", "medium", "low"] = Field(description="Final confidence")
    gaps: list[str] = Field(
        default_factory=list,
        description="Unanswered aspects surfaced to user",
    )
    disclaimer_ar: str = Field(
        default="",
        description="Luna legal disclaimer appended at render time",
    )
    prompt_key: str = Field(
        default="prompt_1",
        description="Which prompt variant produced this (for A/B + logs)",
    )
    model_used: str = Field(
        default="",
        description='Final model that produced the synthesis (e.g. "qwen3.6-plus")',
    )
    validation: "ValidationReport | None" = Field(
        default=None,
        description="Post-validator findings (None if not run)",
    )
    artifact: "Artifact | None" = Field(
        default=None,
        description="Frontend artifact object (None if caller requested raw-only)",
    )
    # Migration 049: per-WI ref state carried out of preprocess_references so
    # the agent_search publisher can persist it to workspace_item_references.
    # Empty default keeps legacy callers (replay tests, CLIs) working.
    ref_to_sub_queries: dict[int, list[int]] = Field(
        default_factory=dict,
        description="Reference.n -> sorted list of 0-based sub_query indices that produced it",
    )
    # Regulation supersession. Set only when a <transitions> block fed a real
    # synthesis. Goes to the chat message alone, never into ``synthesis_md``:
    # the workspace item already says this in the aggregator's own words.
    transition_line: str = Field(
        default="",
        description="Fixed sentence for the chat message; empty with no transition",
    )
    # The user's file sections the answer cites (aggregator_file_refs.md §4.4).
    # Code-side only: excluded from every dump so a run with the flag off — or
    # with no tag — serialises exactly as before. The publisher reads it off the
    # object and writes workspace_item_file_refs.
    file_refs: list[FileRef] = Field(
        default_factory=list,
        exclude=True,
        description="Resolved [F1·S7] / [F1] tags, in order of first mention",
    )


class ValidationReport(BaseModel):
    """Post-validator findings — attached to AggregatorOutput for debugging/A-B."""

    passed: bool = Field(
        description=(
            "True iff the two HARD gates pass: ``citation_ok`` (no dangling "
            "[N] citations) AND ``gap_honesty_ok`` (insufficient sub-queries "
            "are surfaced in gaps[]). ``arabic_only_ok`` and ``structure_ok`` "
            "are surfaced individually below but do NOT block this flag — "
            "they are observational signals only. Narrowed from a 4-gate to "
            "a 2-gate definition in 2026-06; older logs may carry the wider "
            "interpretation."
        ),
    )
    cited_numbers: list[int] = Field(default_factory=list)
    dangling_citations: list[int] = Field(
        default_factory=list,
        description="[n] in synthesis that has no matching reference",
    )
    unused_references: list[int] = Field(
        default_factory=list,
        description="References assigned but never cited",
    )
    ungrounded_snippets: list[int] = Field(
        default_factory=list,
        description="Reference numbers whose snippet is not in any reranker result",
    )
    sub_query_coverage: float = Field(
        default=0.0,
        description="Fraction of sufficient sub-queries with >=1 reference cited",
    )
    query_anchoring_ok: bool = Field(default=True)
    arabic_only_ok: bool = Field(default=True)
    structure_ok: bool = Field(default=True)
    gap_honesty_ok: bool = Field(default=True)
    notes: list[str] = Field(default_factory=list)


class Artifact(BaseModel):
    """Frontend artifact object (matches backend/app/api/artifacts.py schema)."""

    kind: Literal["legal_synthesis"] = "legal_synthesis"
    title: str
    content: str = Field(description="Full synthesis_md + reference list + disclaimer")
    references_json: list[dict] = Field(
        default_factory=list,
        description="Serialized Reference list for interactive citation panel",
    )
    metadata: dict = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Dataclasses (programmatic, not LLM output)
# ---------------------------------------------------------------------------


@dataclass
class AggregatorInput:
    """Everything the aggregator needs to synthesize a final answer.

    URA 2.0 (see ``agents/deep_search_v3/ura/schema.py``) is the canonical
    source of retrieval results. ``ura`` carries the tiered typed artifact;
    ``sub_queries`` is reconstructed from ``ura.sub_queries`` so the
    preprocessor / prompt builder keep their existing shape without having
    to walk the URA tiers themselves.

    Legacy callers that build ``sub_queries`` manually (older CLIs, replay
    tests) are still supported by leaving ``ura=None``. In that case the
    preprocessor falls back to iterating ``sub_queries`` directly.
    """

    original_query: str
    sub_queries: list[RerankerQueryResult]
    domain: Literal["regulations", "cases", "compliance", "multi"] = "regulations"
    session_id: str = ""
    query_id: int = 0
    log_id: str = ""
    prompt_key: str = "prompt_1"
    enable_dcr: bool = False  # Draft-Critique-Rewrite chain (prompt_3 only)
    detail_level: Literal["low", "medium", "high"] = "medium"
    ura: "UnifiedRetrievalArtifact | None" = None
    # Planner-curated context bundle (§4 / §5.3). Default empty preserves
    # pre-redesign behavior; the inner orchestrator wires this in run_retrieval
    # after the planner emits decision.context_labels. The bundle reaches the
    # aggregator user message (rendered before <references>) — NOT any reranker.
    context_blocks: list[ContextBlock] = field(default_factory=list)
    # The documents its case_document blocks numbered (aggregator_file_refs.md
    # §4.2) — ``deep_search_v4.shared.case_documents.FileRefDoc``. Never rendered:
    # the runner resolves the tags in ``synthesis_md`` against it. Empty = no
    # file refs this turn.
    file_ref_docs: list = field(default_factory=list)
    # «البحث التكميلي» (supplementary_search.md §8.1): the earlier reports this
    # turn completes, at most 2, in full. Non-empty is what makes the turn a
    # completion — the runner then adds the completion rules to the prompt.
    # Empty (every ordinary search) = prompt and user message byte-identical.
    prior_reports: list[PriorReport] = field(default_factory=list)
    # The open points the planner chose, verbatim, unescaped; rendered as
    # <completion_focus> on a completion turn only.
    completion_focus_md: str | None = None

    def __post_init__(self) -> None:
        # ``Literal`` on a dataclass field is type-hint only -- not enforced at
        # runtime. This is the last line of defense before the prompt renderer
        # emits ``<detail_level>{value}</detail_level>``.
        if self.detail_level not in ("low", "medium", "high"):
            self.detail_level = "medium"

    @classmethod
    def from_ura(
        cls,
        ura: "UnifiedRetrievalArtifact",
        *,
        prompt_key: str = "prompt_1",
        detail_level: Literal["low", "medium", "high"] = "medium",
        session_id: str = "",
        enable_dcr: bool = False,
    ) -> "AggregatorInput":
        """Build an AggregatorInput from URA 2.0.

        Reconstructs ``sub_queries`` as a list of shared ``RerankerQueryResult``
        dataclasses (one per URA ``sub_queries`` entry), populating each
        entry's ``.results`` with every URA result (across both tiers) whose
        ``appears_in_sub_queries`` contains that sub-query's index.

        ``domain`` is derived from ``ura.produced_by``:
          - exactly one domain flagged True -> that domain
          - more than one (or zero) -> ``"multi"``
        """
        produced_by = ura.produced_by or {}
        flagged = [
            # Map produced_by keys to the aggregator domain literal.
            ("regulations", bool(produced_by.get("reg_search"))),
            ("compliance", bool(produced_by.get("compliance_search"))),
            ("cases", bool(produced_by.get("case_search"))),
        ]
        active = [name for name, on in flagged if on]
        if len(active) == 1:
            domain: Literal["regulations", "cases", "compliance", "multi"] = active[0]  # type: ignore[assignment]
        else:
            domain = "multi"

        all_results = list(ura.high_results or []) + list(ura.medium_results or [])

        # Build `sub_queries` using the shared RerankerQueryResult dataclass.
        sub_queries: list[RerankerQueryResult] = []
        for sq_meta in ura.sub_queries or []:
            sq_idx = sq_meta.get("index")
            if sq_idx is None:
                continue
            sq_idx_int = int(sq_idx)
            sq_domain = sq_meta.get("domain", "regulations")
            # Collect URA results whose appears_in_sub_queries contains this index.
            sq_results = [
                r
                for r in all_results
                if sq_idx_int in (r.appears_in_sub_queries or [])
            ]
            sub_queries.append(
                RerankerQueryResult(
                    query=sq_meta.get("query", "") or "",
                    rationale=sq_meta.get("rationale", "") or "",
                    sufficient=bool(sq_meta.get("sufficient", True)),
                    domain=sq_domain,  # type: ignore[arg-type]
                    results=sq_results,
                    dropped_count=int(sq_meta.get("dropped_count", 0) or 0),
                    summary_note=sq_meta.get("summary_note", "") or "",
                )
            )

        return cls(
            original_query=ura.original_query or "",
            sub_queries=sub_queries,
            domain=domain,
            session_id=session_id or (ura.log_id or ""),
            query_id=int(ura.query_id or 0),
            log_id=ura.log_id or "",
            prompt_key=prompt_key,
            enable_dcr=enable_dcr,
            detail_level=detail_level,
            ura=ura,
        )


AggregatorOutput.model_rebuild()
