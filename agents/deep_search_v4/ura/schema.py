"""Unified Retrieval Artifact (URA) schema -- v3.0.

URA is the canonical merged retrieval object that flows from the domain
executors (reg_search — now spanning regulations, appendixes, circulars and
services via the unified ``search_topics`` corpus — and case_search) into the
aggregator. A single ``UnifiedRetrievalArtifact`` carries:

- ``high_results`` / ``medium_results`` -- relevance-tiered buckets.
- Per-domain result classes -- ``RegURAResult``, ``ComplianceURAResult``,
  ``CircularURAResult``, ``CaseURAResult``, ``PrincipleURAResult`` (an official
  judicial principle — the one item BOTH executors can surface) and
  ``ArticleURAResult`` (one مادة, used only for the Article 40 pin) -- wired
  through a Pydantic discriminated union on the ``domain`` field.

v3.0 reshape (URA Two-View Reframe):
- Each result class holds the **full unfolded data** for its kept result.
- Two typed projections per result -- ``.for_aggregator()`` (synthesis input)
  and ``.for_reference()`` (citation metadata). The generic ``title`` /
  ``content`` fields are gone from the base; each domain names its own.
- The heavy fields (full content, cross-refs, landing urls, entity names) are
  filled post-merge by ``ura/enrich.py`` -- the adapters build lightweight
  shells, ``enrich_ura`` mutates them in place.

Mutation contract (load-bearing): these models MUST stay plain ``BaseModel`` --
no ``frozen=True``, no ``validate_assignment=True``. ``ura/enrich.py`` mutates
result instances in place after the merger builds them.
"""
from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field

from shared.library.supersession import Transition

Domain = Literal[
    "regulations",
    "compliance",
    "circulars",
    "cases",
    # An official judicial principle (``official_principles``). Shared by BOTH
    # executors under one ``principle:<id>`` ref_id so the merger collapses a
    # double find into one [n] (plan official_principles_refs.md D1).
    "principles",
    # ONE مادة (``articles_v2``). deep_search never retrieves one; it exists for
    # the Article 40 pin (``ura/pinned.py``) and matches the wire shape
    # simple_search already emits (``domain='articles'``, ``article_full``).
    "articles",
]


# -- Cross-ref caps -- applied at projection time, not at fetch time ----------
# enrich.py fetches + dedups every cross-ref; the projections truncate.
MAX_CROSS_REFS_AGG_REG = 5     # reg aggregator view
MAX_CROSS_REFS_AGG_CASE = 3    # case aggregator view (referenced_regulations)
MAX_CROSS_REFS_REF = 10        # both domains, reference view


# -- Circular content cap (D11) ----------------------------------------------
# Aggregator view = full circular content capped at 4,000 chars (p90=3,958;
# max outlier 168,782) with an Arabic truncation marker. The cap is applied at
# adapter time so the persisted URA never carries the 168k outlier; the user
# view (uncapped full content) is rebuilt from the DB downstream (Wave 3).
MAX_CIRCULAR_CONTENT_AGG = 4_000
CIRCULAR_TRUNCATION_MARKER = "… [اقتُطع النص]"


def cap_circular_content(
    text: str | None, limit: int = MAX_CIRCULAR_CONTENT_AGG
) -> str:
    """Return circular content capped at ``limit`` chars with the D11 marker.

    Text at or under the cap is returned trimmed; longer text is cut at the cap
    and suffixed with :data:`CIRCULAR_TRUNCATION_MARKER`.
    """
    s = (text or "").strip()
    if len(s) <= limit:
        return s
    return s[:limit].rstrip() + " " + CIRCULAR_TRUNCATION_MARKER


# ---------------------------------------------------------------------------
# Cross-reference
# ---------------------------------------------------------------------------


class CrossRef(BaseModel):
    """One resolved cross-reference from a chunk (or case) to a target unit.

    ``target_type`` is an open ``str`` (NOT a ``Literal``) on purpose -- a new
    type (``appendix``) is being added and persisted artifacts must reload
    without a validation error. Renders as
    ``{target_reg_title}, {target_type}:{target_number}`` + ``content``.
    """

    target_type: str = ""
    target_reg_title: str = ""
    target_number: int | None = None
    relation: str = ""
    content: str = ""  # resolved body; "" when unresolved / null target_id


# Parity with the PUBLIC article page's free window
# (``library_service.ARTICLE_FREE_CHARS``). Deliberately duplicated rather than
# imported: agents/ must not depend on backend/.
CROSS_REF_REFERENCE_FREE_CHARS = 500


# Resolver-telemetry keys the case pipeline wrote into every
# ``referenced_regulations`` entry — internal corpus/chunk ids and match
# scores, dropped from any client-bound (reference-view) projection.
_CASE_REF_INTERNAL_KEYS = frozenset(
    {
        "regulation_id",
        "target_chunk_ids",
        "confidence",
        "bm25_score",
        "vector_score",
        "combined_score",
        "match_method",
    }
)


def _cut_cross_ref_body(body: str) -> str:
    """Cut one body to the free window on a word boundary."""
    if len(body) <= CROSS_REF_REFERENCE_FREE_CHARS:
        return body
    cut = body[:CROSS_REF_REFERENCE_FREE_CHARS]
    space = cut.rfind(" ")
    if space > 0:
        cut = cut[:space]
    return cut.rstrip() + " …"


def gate_cross_refs_for_reference(refs: list) -> list:
    """Truncate cross-referenced مادة bodies on the way into a REFERENCE view.

    The access-tiers work moved full source bodies behind a metered reveal, but
    ``cross_refs[].content`` carries the resolved body of each cross-referenced
    مادة -- up to ``MAX_CROSS_REFS_REF`` of them per reference, shipped free in
    the citation-list payload. Measured on live panels that was 21.7% of the
    remaining payload (one panel 64.7%), i.e. a free side-channel to exactly the
    مواد bodies an ``article`` unlock costs 1 to open.

    The plan (§6.2) says keep ``cross_refs``, and §1.3 puts *citation lists (the
    mesh)* in the never-gated class -- but it puts *regulation article bodies* in
    the PARTIALLY GATED class (§1.4). Both hold: the mesh survives intact
    (target_reg_title, target_type, target_number, relation), while the body is
    cut to the same window the public article page already shows anonymously.
    Chat therefore leaks nothing a logged-out visitor cannot already read, and
    the panel keeps the context that makes a cross-reference useful.

    ``for_aggregator`` is deliberately NOT gated -- the model needs the full text
    to reason, and that payload never reaches the user.

    Handles BOTH shapes that feed ``ReferenceView``: the regulation domain passes
    ``CrossRef`` models, while the case domain's ``referenced_regulations`` is a
    ``list[dict]``. Both land in the same panel, so both must be gated.

    Case dicts additionally get sanitised: the pipeline's resolver wrote its
    telemetry into each entry (``regulation_id``, ``target_chunk_ids``,
    ``confidence``, bm25/vector/combined scores, ``match_method``) — internal
    ids that must not ship in a client payload — and stores its body under
    ``reference_content``, which the free-window cut must cover too.
    """
    out: list = []
    for cr in refs:
        if isinstance(cr, dict):
            cleaned = {
                k: v for k, v in cr.items() if k not in _CASE_REF_INTERNAL_KEYS
            }
            for body_key in ("content", "reference_content"):
                body = str(cleaned.get(body_key) or "")
                if len(body) > CROSS_REF_REFERENCE_FREE_CHARS:
                    cleaned[body_key] = _cut_cross_ref_body(body)
            out.append(cleaned)
            continue

        body = getattr(cr, "content", "") or ""
        if len(body) <= CROSS_REF_REFERENCE_FREE_CHARS:
            out.append(cr)
        else:
            out.append(cr.model_copy(update={"content": _cut_cross_ref_body(body)}))
    return out


# ---------------------------------------------------------------------------
# Projection target models
# ---------------------------------------------------------------------------


class AggregatorItem(BaseModel):
    """Trimmed projection a URA result exposes to the aggregator prompt builder.

    Flat and ``domain``-tagged -- each domain fills only its own subset of
    fields. The prompt builder switches on ``domain``.

    ``n`` is the **shared citation index** -- the same 1-based number the
    preprocessor stamps on the matching ``Reference``. ``for_aggregator(n)``
    receives it from the preprocessor (the URA result cannot know its own tier
    position). It is what the aggregator cites inline as ``[n]``; both
    projections are keyed by this single index.
    """

    ref_id: str
    n: int = 0
    domain: Domain
    relevance: Literal["high", "medium"]
    # regulations
    reg_title: str = ""
    reg_scope: str = ""
    # Status line for the parent law: the repeal line («ملغي — لم يعد سارياً»),
    # else the draft line («مسودة طرحت للاستطلاع العام — …»), else "" — rendered
    # into the prompt as a ``<status>`` sibling of
    # ``<regulation>``, NOT folded into ``<content>``: ``build_snippet`` takes
    # the first 500 chars of the rendered CONTENT for the UI hover, so a header
    # prepended there would evict the actual legal text from every regulation
    # snippet (the same trap already documented for circulars in
    # ``build_snippet``).
    reg_status: str = ""
    # A regulation in a live transition: which side of the pair this is (``old``
    # / ``new``, rendered as ``<version>``) and what the turn's ``<transitions>``
    # block is built from. ""/[] for every other regulation, so nothing renders.
    reg_version: str = ""
    reg_transitions: list[Transition] = Field(default_factory=list)
    chunk_content: str = ""
    cross_refs: list[CrossRef] = Field(default_factory=list)
    corpus: str = ""  # "appendix" -> (ملحق) tag; "" for the main statutory body
    # compliance
    service_name: str = ""
    service_context: str = ""
    provider_name: str = ""
    # circulars
    circular_title: str = ""
    circular_content: str = ""
    entity_name: str = ""
    # cases
    case_number: str | None = None
    # DERIVED SUMMARY, not the ruling text: `cases.summary` (structured markdown
    # — ## الملخص / ## الوقائع / ## المطالبات / ## اسانيد … / ## التسبيب /
    # ## المنطوق), clipped to 6k by `case_search/unfold_ura.py`. Decision D2 in
    # `.claude/plans/case_topics_loop.md`. The full ruling text is no longer in
    # the synthesis prompt — do NOT assert findings the summary does not state.
    case_content: str = ""
    court: str = ""
    court_level: str = ""  # first_instance | appeal | supreme (informational, D5)
    # Gregorian year of the ruling, rendered as «سنة القضية: 1989» so the
    # aggregator can prefer the statutory text / newer rulings over an old one.
    year_gregorian: int | None = None
    referenced_regulations: list[dict] = Field(default_factory=list)
    # principles (D5 — the FULL principle: number, chapter, rule, decisions).
    # ``entity_name`` (above) carries the issuing bodies joined «، ».
    principle_no: int | None = None
    principle_chapter: str = ""
    principle_text: str = ""
    # Each ``{"body", "decision_no", "date_hijri"}`` — Latin digits, full body
    # names (never the stored ``content``, which carries Arabic-Indic digits
    # and the «م ق د» codes).
    principle_decisions: list[dict] = Field(default_factory=list)
    # articles (the Article 40 pin). ``reg_title`` (above) is the parent نظام.
    article_number: str = ""
    article_content: str = ""


class ReferenceView(BaseModel):
    """Trimmed projection a URA result exposes to the citation builder.

    The aggregator preprocessor stamps the 1-based ``n`` and attaches the
    ``source_view`` to turn this into a final ``Reference`` -- those two are
    preprocessor concerns, not something a URA result can produce.
    """

    ref_id: str
    domain: Domain
    source_type: str
    relevance: Literal["high", "medium"]
    # regulations
    reg_title: str = ""
    landing_url: str = ""
    # regulations_v2.doc_type_raw (لائحة / تنظيم / دليل / …) — the reference
    # card's type chip. "" when the corpus has no determined type; the UI then
    # falls back to its generic نظام label.
    doc_type: str = ""
    # The parent regulation's ``reg_status`` (repeal, else draft, else ""),
    # carried to ``Reference.status_note`` — in-process only, for the writer's
    # reference lines and the extended merger's ``<status>`` / ``<draft>``.
    status_note: str = ""
    cross_refs: list[CrossRef] = Field(default_factory=list)
    corpus: str = ""  # "appendix" -> (ملحق) tag; "" for the main statutory body
    # compliance
    service_name: str = ""
    provider_name: str = ""
    service_url: str = ""
    url: str = ""
    # circulars (entity_name is shared with cases, below)
    circular_title: str = ""
    source_url: str = ""
    # cases
    case_number: str | None = None
    judgment_number: str | None = None
    court: str | None = None
    city: str | None = None
    details_url: str | None = None
    entity_name: str = ""
    # Free-text Hijri date («17 ربيع الآخر 1444»), carried so
    # ``preprocessor._reference_from_ura`` can reduce it to the bare year with
    # ``judgment_naming.hijri_year`` — the ONE parser that knows about tashkeel,
    # Arabic-Indic digits and the plausible-year range. Raw here, derived there:
    # the reference the frontend receives carries the year alone.
    date_hijri: str | None = None
    referenced_regulations: list[dict] = Field(default_factory=list)
    # DERIVATION INPUT ONLY — these two feed ``shared.seo.judgment_naming``
    # ``judgment_subject()`` so a judgment reference card is labelled with what
    # the ruling is ABOUT, and with the identical sentence the /judgments page
    # prints as its H1. A ``ReferenceView`` is a transient intermediate consumed
    # by ``preprocessor._reference_from_ura`` and is never serialized to a
    # client, which is what makes carrying ``summary`` (the 6k-clipped
    # ``cases.summary``) here safe: it is read, reduced to a title, discarded.
    # Do NOT dump a ReferenceView into a response.
    short_summary: str = ""
    summary: str = ""
    # principles — ``entity_name`` carries the issuing bodies, ``url`` the
    # source PDF (``official_principles.source->>'source_url'``).
    principle_title: str = ""      # «المبدأ رقم N — {الباب}»
    decision_line: str = ""        # «القرار 162/5 بتاريخ 24/3/1415هـ» (· joined)
    # articles — ``reg_title`` / ``landing_url`` / ``doc_type`` are shared with
    # the regulations domain above.
    article_number: str = ""


# ---------------------------------------------------------------------------
# URA result classes
# ---------------------------------------------------------------------------


class URAResultBase(BaseModel):
    """Cross-domain plumbing shared by every URA result.

    No generic ``title`` / ``content`` -- each domain names its own content
    fields (v3.0). ``domain`` (the discriminator) lives on each subclass.
    """

    ref_id: str
    source_type: str
    relevance: Literal["high", "medium"]
    reasoning: str = ""
    appears_in_sub_queries: list[int] = Field(default_factory=list)
    rrf_max: float = 0.0


class RegURAResult(URAResultBase):
    """Regulations-domain URA result (one kept chunk).

    The adapter builds the shell (base fields only); ``ura/enrich.py`` fills
    every field below post-merge.
    """

    domain: Literal["regulations"] = "regulations"
    reg_title: str = ""
    reg_scope: str = ""
    # The repeal line («ملغي — لم يعد سارياً») when ``regulations_v2.status_class``
    # is 'cancelled', else the draft line («مسودة طرحت للاستطلاع العام — …») for
    # consultation_ended / under_consultation / in_progress, else ""
    # (``shared.library.supersession.aggregator_status``). Filled by
    # ``ura/enrich.py``; the reranker never reads it (it builds its own,
    # repeal-only line). A URA stored before 2026-12-15 holds "" for a draft:
    # ``supplementary`` re-reads the status of what it carries. UNLIKE ``doc_type`` this IS projected into
    # ``for_aggregator()``: a repealed text presented as current law is the
    # single worst failure this pipeline can produce, and that is worth the
    # prompt-surface change (and the one-time cache miss) it costs.
    #
    # A row in a live transition gets "" here whatever its status_class says:
    # the static repeal rule would otherwise fire on law that can still apply.
    # ``reg_transitions`` says what it means instead, and ``reg_version`` which
    # side of the pair it is. See ``supersession.aggregator_status``.
    reg_status: str = ""
    reg_version: str = ""
    # Live only, and ``exclude`` is load-bearing: every result of a pair carries
    # the whole note (~8 KB), and ``ura.model_dump()`` is what fills
    # ``retrieval_artifacts.ura_json``. Stored, 27 results would take 213 KiB of
    # ``generation_context``'s 256 KiB budget and survive the trim ladder, which
    # cuts statute text first. The note stays on the regulation row.
    reg_transitions: list[Transition] = Field(default_factory=list, exclude=True)
    chunk_content: str = ""
    chunk_context: str = ""        # stored only
    cross_refs: list[CrossRef] = Field(default_factory=list)
    landing_url: str = ""
    # regulations_v2.doc_type_raw — display-only (reference card type chip).
    # Deliberately NOT projected into for_aggregator(): the synthesis prompt
    # surface is unchanged, so the prompt-cache prefix stays intact.
    doc_type: str = ""
    pdf_url: str = ""              # stored only
    owns: dict = Field(default_factory=dict)  # stored only
    corpus: str = ""              # "appendix" -> (ملحق) tag (D13); "" = main body

    # -- The display fork (chunk_table_rendering.md §4.1, D1/D2/D10) ---------
    # Every table in the reg corpus was OCR'd and CONVERTED TO PROSE before
    # ingestion, because prose is what BM25 indexes and what the model reads.
    # ``chunk_content`` above IS that prose and stays that prose. The two fields
    # below carry the USER view alongside it — never instead of it.
    #
    # ⚠ BOTH ARE STORED ONLY, and that is the load-bearing part. Neither is
    # projected by ``for_aggregator()``, exactly as ``chunk_context``,
    # ``pdf_url``, ``owns`` and ``doc_type`` already are not:
    #
    #   * D2 — ``content_display`` has table content REMOVED (each table
    #     collapsed to a one-line ``TBL_…`` token). Prompting on it would
    #     silently feed the synthesis model a statute with its tables deleted,
    #     and it is a one-line mistake to make.
    #   * The prompt surface must stay BYTE-IDENTICAL so the prompt-cache prefix
    #     is untouched — the same argument ``doc_type`` is already excluded
    #     under. (``reg_status`` is the one deliberate exception, for a reason
    #     documented on that field.)
    #
    # Filled ONLY when ``ura.enrich._enrich_regulations`` is called with
    # ``with_tables=True`` — i.e. from the مراجع reveal, never from the live
    # search turn (D10). On every live URA both stay at their defaults, which is
    # also what keeps persisted retrieval artifacts free of the corpus's 29 MB
    # of table markup.
    #: ``chunks_v2.content_display`` — the same text as ``chunk_content`` with
    #: each confidently-resolved table collapsed to a whole-line ``TBL_…``
    #: token. ``""`` when the chunk has no table to swap (82% of the corpus) or
    #: when tables were not requested. Never embed, index or prompt on it.
    chunk_display: str = ""        # stored only — NEVER in for_aggregator()
    #: Raw ``chunk_tables_v2`` rows for this chunk: ``table_ref``, ``chunk_id``,
    #: ``table_html``, ``table_md``. RAW — ``table_html`` is unsanitized corpus
    #: markup here, and only ``shared.library.chunk_tables.tables_by_ref`` may
    #: turn it into something a view renders.
    chunk_tables: list[dict] = Field(default_factory=list)  # stored only

    # -- The AGENT fork (chunk_image_rendering.md §4.1, D1/D12/D13) ----------
    # The mirror of the display fork above, and deliberately the OPPOSITE call.
    # A table was flattened into PROSE before ingestion, so ``chunk_content``
    # already carried its law and the model needed nothing — which is why the
    # two fields above are reveal-only. A figure was flattened into NOTHING BUT
    # ITS OWN FILE PATH (``![img-1.jpeg](images/page_005_img_001.jpeg)``), so
    # the aggregator has been reading a filename where a diagram belongs, and
    # reading nothing at all where the figure carries the answer. Here the
    # broken consumer IS the hot path, so the read rides the live turn — bounded
    # by ``chunks_v2.has_images``, true on 1,598 of 48,429 chunks (D12).
    #: ``chunks_v2.content`` with every image span replaced by the figure's
    #: WORDS: the caption, the description, and — when the row's
    #: ``contains_text`` was set — the text the figure itself carries, which is
    #: where a photographed spec table's numbers live. Capped per chunk at
    #: ``AGENT_FIGURE_BUDGET``, past which the remaining figures collapse to
    #: their captions plus a «(+N صورة أخرى لم تُدرج)» line, so the model is TOLD
    #: what it is not being shown (D13).
    #:
    #: ``""`` for the 96.7% of chunks that carry no figure. Filled by
    #: ``ura/enrich.py`` on BOTH paths.
    #:
    #: ⚠ NEVER indexed, embedded or reranked. ``chunk_content`` stays what BM25,
    #: ``search_topics``, the embedder and every reranker read, image markup and
    #: all (D2) — this string rides BESIDE it, never over it.
    chunk_agent_content: str = ""
    #: Raw ``chunk_images`` rows for this chunk: ``chunk_id``, ``image_ref``,
    #: ``source_basename``, ``title``, ``description``, ``transcribed_text``,
    #: ``contains_text``, ``storage_path``, ``uploaded_at``, ``meta``. RAW —
    #: only ``shared.library.chunk_images.images_by_chunk`` may turn one into
    #: something a view renders, because the ``uploaded_at`` check (D6), the
    #: ``storage_path`` URL rule (D7, 575 of 5,347 rows are PNG) and the
    #: ``contains_text`` gate on the transcription all live in that constructor.
    #:
    #: Stored only, and read by exactly one consumer:
    #: ``source_viewer._reg_display_segments`` builds مراجع's figures from it.
    #: It is NEVER projected into a prompt — the figure's words already travel
    #: in ``chunk_agent_content``, and nothing about the image itself (no URL,
    #: no bucket path, no bytes) is of any use to a model that cannot open it.
    chunk_images: list[dict] = Field(default_factory=list)  # stored only

    def for_aggregator(self, n: int = 0) -> AggregatorItem:
        return AggregatorItem(
            ref_id=self.ref_id,
            n=n,
            domain="regulations",
            relevance=self.relevance,
            reg_title=self.reg_title,
            reg_scope=self.reg_scope,
            reg_status=self.reg_status,
            reg_version=self.reg_version,
            reg_transitions=list(self.reg_transitions),
            # The figure's WORDS where the corpus wrote a filename (§4.1).
            # ``chunk_agent_content`` is "" on the 96.7% of chunks that carry no
            # figure, so this is ``chunk_content`` byte-for-byte on all of them.
            # Where it is not, the change is confined to the per-item region of
            # the prompt — which varies by query anyway — while the STRUCTURE of
            # ``AggregatorItem`` is unchanged, so the cached prefix (system
            # prompt + scaffolding) is untouched. Same trade ``reg_status``
            # already shipped under, and it buys a model that stops reading
            # ``page_005_img_001.jpeg`` as if it were law.
            chunk_content=self.chunk_agent_content or self.chunk_content,
            cross_refs=list(self.cross_refs[:MAX_CROSS_REFS_AGG_REG]),
            corpus=self.corpus,
        )

    def for_reference(self) -> ReferenceView:
        return ReferenceView(
            ref_id=self.ref_id,
            domain="regulations",
            source_type=self.source_type,
            relevance=self.relevance,
            reg_title=self.reg_title,
            landing_url=self.landing_url,
            doc_type=self.doc_type,
            status_note=self.reg_status,
            cross_refs=gate_cross_refs_for_reference(
                self.cross_refs[:MAX_CROSS_REFS_REF]
            ),
            corpus=self.corpus,
        )


class ComplianceURAResult(URAResultBase):
    """Compliance-domain URA result (one government service).

    The compliance adapter already carries every field below -- ``enrich_ura``
    is a no-op for this domain.
    """

    domain: Literal["compliance"] = "compliance"
    service_name: str = ""
    service_context: str = ""     # compact user/reference view (D10)
    provider_name: str = ""
    service_url: str = ""
    url: str = ""                 # fallback link for service_url
    service_ref: str = ""         # stored only -- mints ref_id upstream
    sectors: list[str] = Field(default_factory=list)  # stored only
    is_most_used: bool = False    # stored only
    is_proactive: bool = False    # stored only
    # Structured payload for the RICH aggregator view (D10 / §1d). Optional:
    # absent on old stored refs + references_service-rebuilt shells, in which
    # case ``for_aggregator`` falls back to ``service_context``.
    intro_title: str = ""
    intro_description: str = ""
    steps: list[str] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)
    required_documents: list[str] = Field(default_factory=list)

    def for_aggregator(self, n: int = 0) -> AggregatorItem:
        # RICH aggregator view (D10): build from the structured fields, falling
        # back to the compact ``service_context`` when they are absent.
        from agents.deep_search_v4.ura.services_unfold import (
            build_service_aggregator_content,
        )

        content = build_service_aggregator_content(
            service_name=self.service_name,
            intro_title=self.intro_title,
            provider_name=self.provider_name,
            intro_description=self.intro_description,
            steps=self.steps,
            requirements=self.requirements,
            required_documents=self.required_documents,
            service_url=self.service_url,
            url=self.url,
            fallback_context=self.service_context,
        )
        return AggregatorItem(
            ref_id=self.ref_id,
            n=n,
            domain="compliance",
            relevance=self.relevance,
            service_name=self.service_name,
            service_context=content,
            provider_name=self.provider_name,
        )

    def for_reference(self) -> ReferenceView:
        return ReferenceView(
            ref_id=self.ref_id,
            domain="compliance",
            source_type=self.source_type,
            relevance=self.relevance,
            service_name=self.service_name,
            provider_name=self.provider_name,
            service_url=self.service_url,
            url=self.url,
        )


class CircularURAResult(URAResultBase):
    """Circulars-domain URA result (one ministerial circular — تعميم).

    New under the unified ``search_topics`` corpus (D5/D9). Circular rows arrive
    fully hydrated from the reg_search loop, so the type-aware ``reg_adapter``
    carries every field below at adapter time — ``ura/enrich.py`` is a no-op for
    this domain (mirrors compliance).

    ``content`` holds the **aggregator view** (D11): the full circular body
    capped at :data:`MAX_CIRCULAR_CONTENT_AGG` chars with an Arabic truncation
    marker. The uncapped user view is rebuilt from the DB downstream (Wave 3).
    """

    domain: Literal["circulars"] = "circulars"
    circ_ref: str = ""
    title: str = ""
    entity_name: str = ""
    content: str = ""             # aggregator view: capped 4k + truncation marker
    source_url: str = ""          # circulars.source
    sectors: list[str] = Field(default_factory=list)  # stored only

    def for_aggregator(self, n: int = 0) -> AggregatorItem:
        return AggregatorItem(
            ref_id=self.ref_id,
            n=n,
            domain="circulars",
            relevance=self.relevance,
            circular_title=self.title,
            circular_content=self.content,
            entity_name=self.entity_name,
        )

    def for_reference(self) -> ReferenceView:
        return ReferenceView(
            ref_id=self.ref_id,
            domain="circulars",
            source_type=self.source_type,
            relevance=self.relevance,
            circular_title=self.title,
            entity_name=self.entity_name,
            source_url=self.source_url,
        )


class CaseURAResult(URAResultBase):
    """Cases-domain URA result (one court ruling).

    The case adapter carries case content / metadata; ``enrich_ura`` adds the
    reference-view fields the reranker output lacks (``details_url`` and the
    resolved ``entity_name``).

    ``case_content`` holds the **aggregator view** (D2): `cases.summary`
    clipped to 6k chars by ``case_search/unfold_ura.py`` — a derived structured
    summary, NOT the raw ruling text. The full ruling is rebuilt from the DB for
    the user-facing source view (``source_viewer.py``).
    """

    domain: Literal["cases"] = "cases"
    case_number: str | None = None
    case_content: str = ""        # aggregator view: cases.summary, clipped 6k
    # ``cases.short_summary`` — a one-sentence statement of the dispute, present
    # on 29,567 of 30,531 rows. Filled by ``ura/enrich._enrich_cases`` on EVERY
    # path (it is ~200 chars, so it is never behind the ``with_summary`` flag),
    # because it is the first source ``judgment_subject()`` reads and therefore
    # what keeps a reference card's label identical to the /judgments H1.
    short_summary: str = ""
    referenced_regulations: list[dict] = Field(default_factory=list)
    judgment_number: str | None = None
    court: str | None = None
    city: str | None = None
    details_url: str | None = None
    entity_name: str = ""
    entity_id: str | None = None  # stored only -- entity_name resolve key
    title: str = ""               # stored only
    # first_instance | appeal | supreme -- surfaced in the aggregator view as
    # ``المحكمة: {court} ({level})``. Informational only (D5): no retrieval
    # boost, no reranker instruction to prefer appeal/supreme.
    court_level: str | None = None
    date_hijri: str | None = None   # stored only
    year_gregorian: int | None = None  # → AggregatorItem («سنة القضية»)
    legal_domains: list[str] = Field(default_factory=list)  # stored only
    appeal_result: str | None = None  # stored only

    def for_aggregator(self, n: int = 0) -> AggregatorItem:
        return AggregatorItem(
            ref_id=self.ref_id,
            n=n,
            domain="cases",
            relevance=self.relevance,
            case_number=self.case_number,
            case_content=self.case_content,
            court=self.court or "",
            court_level=self.court_level or "",
            year_gregorian=self.year_gregorian,
            referenced_regulations=list(
                self.referenced_regulations[:MAX_CROSS_REFS_AGG_CASE]
            ),
        )

    def for_reference(self) -> ReferenceView:
        return ReferenceView(
            ref_id=self.ref_id,
            domain="cases",
            source_type=self.source_type,
            relevance=self.relevance,
            case_number=self.case_number,
            judgment_number=self.judgment_number,
            court=self.court,
            city=self.city,
            details_url=self.details_url,
            entity_name=self.entity_name,
            date_hijri=self.date_hijri,
            referenced_regulations=gate_cross_refs_for_reference(
                self.referenced_regulations[:MAX_CROSS_REFS_REF]
            ),
            # Title-derivation inputs (see ReferenceView). ``case_content`` IS
            # ``cases.summary`` (clipped to 6k, already pipeline-stripped);
            # ``judgment_subject`` reads only its first meaningful line, so the
            # clip is irrelevant to the label.
            short_summary=self.short_summary,
            summary=self.case_content,
        )


class PrincipleURAResult(URAResultBase):
    """Principles-domain URA result (one official judicial principle — مبدأ قضائي).

    The ONE item both executors can surface (plan D1): the reg reranker keeps it
    from ``search_topics`` and the case reranker from ``case_topics``, and both
    adapters build this same shell under ``ref_id='principle:<official_principles.id>'``
    (``ura/principles.principle_from_row``), so the merger's ``ref_id`` dedup
    collapses a double find into one [n].

    The reg side arrives with every field below (the search row carries them);
    the case side with the rule text alone. ``ura/enrich.py`` hydrates every
    principle from ``official_principles`` in one batched read, which is what
    makes the two shells identical by the time the aggregator sees them.

    ``decisions`` are the row's ``citations`` reduced to ``{"body",
    "decision_no", "date_hijri"}`` — Latin digits, the issuing body by its FULL
    name. Never derived from ``official_principles.content``, which carries
    Arabic-Indic digits and the «م ق د» codes (plan D5).
    """

    domain: Literal["principles"] = "principles"
    source_type: str = "official_principle"
    principle_id: str
    principle_ref: str = ""         # stored only (e.g. «18329_principles_0001»)
    entity_ref: str = ""            # the corpus («18329»); drives the Art. 40 pin
    principle_no: int | None = None
    chapter_title: str = ""         # «الباب» — "" when a corpus has none
    text: str = ""                  # the rule itself
    decisions: list[dict] = Field(default_factory=list)
    # Fallback for the body names when a corpus carries no citations (17486 is
    # unclassified — the design must not assume citations exist).
    issuing_body_names: list[str] = Field(default_factory=list)
    source_url: str = ""            # source->>'source_url' — the official exit
    pages: list[int] = Field(default_factory=list)  # source->'pages', deduped

    def body_names(self) -> list[str]:
        """Distinct issuing-body full names, in order of first appearance."""
        from agents.deep_search_v4.ura.principles import principle_body_names

        return principle_body_names(self.decisions, self.issuing_body_names)

    def for_aggregator(self, n: int = 0) -> AggregatorItem:
        return AggregatorItem(
            ref_id=self.ref_id,
            n=n,
            domain="principles",
            relevance=self.relevance,
            entity_name="، ".join(self.body_names()),
            principle_no=self.principle_no,
            principle_chapter=self.chapter_title,
            principle_text=self.text,
            principle_decisions=[dict(d) for d in self.decisions],
        )

    def for_reference(self) -> ReferenceView:
        from agents.deep_search_v4.ura.principles import (
            principle_decision_line,
            principle_title,
        )

        return ReferenceView(
            ref_id=self.ref_id,
            domain="principles",
            source_type=self.source_type,
            relevance=self.relevance,
            entity_name="، ".join(self.body_names()),
            url=self.source_url,
            principle_title=principle_title(self.principle_no, self.chapter_title),
            decision_line=principle_decision_line(self.decisions),
        )


class ArticleURAResult(URAResultBase):
    """Articles-domain URA result (ONE مادة — ``articles_v2``).

    deep_search never retrieves a مادة as an object; this exists for the
    Article 40 pin (``ura/pinned.py``), which arrives fully hydrated — so
    ``enrich_ura`` is a no-op for this domain.

    Its projections reproduce the wire shape simple_search already ships for one
    مادة — ``domain='articles'``, ``source_type='article_full'``,
    ``ref_id='article:<articles_v2.id>'`` — so the backend's existing
    ``articles`` shells, the ``article_full`` source view and the frontend arm
    all apply unchanged.
    """

    domain: Literal["articles"] = "articles"
    source_type: str = "article_full"
    article_id: str
    regulation_id: str = ""
    article_number: str = ""        # TEXT — the corpus carries «7-4», «81 مكرر»
    reg_title: str = ""             # parent نظام (clean_title, else title)
    content: str = ""               # FULL articles_v2.content
    landing_url: str = ""           # parent regulations_v2.landing_url
    doc_type: str = ""              # parent doc_type_raw («لائحة تنفيذية» …)

    def for_aggregator(self, n: int = 0) -> AggregatorItem:
        return AggregatorItem(
            ref_id=self.ref_id,
            n=n,
            domain="articles",
            relevance=self.relevance,
            reg_title=self.reg_title,
            article_number=self.article_number,
            article_content=self.content,
        )

    def for_reference(self) -> ReferenceView:
        return ReferenceView(
            ref_id=self.ref_id,
            domain="articles",
            source_type=self.source_type,
            relevance=self.relevance,
            reg_title=self.reg_title,
            landing_url=self.landing_url,
            doc_type=self.doc_type,
            article_number=self.article_number,
        )


URAResult = Annotated[
    Union[
        RegURAResult,
        ComplianceURAResult,
        CircularURAResult,
        CaseURAResult,
        PrincipleURAResult,
        ArticleURAResult,
    ],
    Field(discriminator="domain"),
]


class UnifiedRetrievalArtifact(BaseModel):
    """Tiered, typed retrieval artifact consumed by the aggregator."""

    schema_version: str = "3.0"
    query_id: int = 0
    log_id: str = ""
    original_query: str = ""
    produced_at: str = ""
    produced_by: dict = Field(
        default_factory=lambda: {
            "reg_search": False,
            "compliance_search": False,
            "case_search": False,
        }
    )
    sub_queries: list[dict] = Field(default_factory=list)
    high_results: list[URAResult] = Field(default_factory=list)
    medium_results: list[URAResult] = Field(default_factory=list)
    dropped: list[dict] = Field(default_factory=list)
    sector_filter: list[str] = Field(default_factory=list)


__all__ = [
    "Domain",
    "CrossRef",
    "AggregatorItem",
    "ReferenceView",
    "URAResultBase",
    "RegURAResult",
    "ComplianceURAResult",
    "CircularURAResult",
    "CaseURAResult",
    "PrincipleURAResult",
    "ArticleURAResult",
    "URAResult",
    "UnifiedRetrievalArtifact",
    "MAX_CROSS_REFS_AGG_REG",
    "MAX_CROSS_REFS_AGG_CASE",
    "MAX_CROSS_REFS_REF",
    "CROSS_REF_REFERENCE_FREE_CHARS",
    "gate_cross_refs_for_reference",
    "MAX_CIRCULAR_CONTENT_AGG",
    "CIRCULAR_TRUNCATION_MARKER",
    "cap_circular_content",
]
