"""Contracts for the artifact_analyzer (Layer-4 Memory, plan artifact_analyzer.md).

The analyzer decides whether what this conversation already holds answers the
user's message, so a follow-up does not re-run a full deep search. Three layers
of shape live here:

- ``AnalyzerCall``    what the caller hands in.
- ``AnalyzerOutputLLM`` what the model emits, on the R1/S1 label surface.
- ``AnalyzerResult``  what the caller gets, after code has verified every quote
  and applied the verdict rules (``verify.py``). The model's verdict is an
  input to that step, not the answer.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Sequence

from pydantic import BaseModel, Field

Verdict = Literal["sufficient", "partial", "insufficient"]

#: Up to this many reports the analyzer reads them all. Above it, the router's
#: picks are read (the newest ones when it picked none). A «بحث شامل» — its
#: merged answer and the reports it merged — counts, and is picked, as one, and
#: only its merged answer is read: unless the user points at one of its reports,
#: which is then read instead (``context.select_units``).
MAX_REPORTS_WITHOUT_PICK = 3

#: Chat rows before the current message.
CONVERSATION_ROWS = 6

#: ``VerifiedQuote.domain`` of a quote from one of the user's own files (plan
#: analyzer_attachments.md D4). Its ``open_key`` is the file's workspace item id.
FILE_DOMAIN = "attachment"
#: How a file quote's source reads where the deep search receives it (the handoff).
FILE_SOURCE_AR = "مستند المستخدم «{title}»"


# ── LLM surface ──────────────────────────────────────────────────────────────


class QuoteLLM(BaseModel):
    source: str = Field(
        description=(
            "Where the text is from: a report label (R1) or the label of a source "
            "you opened with open_sources (S3). Never a source you did not open."
        ),
    )
    text: str = Field(
        description="The passage copied word for word. Never reworded, never a summary.",
    )


class MissingLLM(BaseModel):
    text: str = Field(
        description=(
            "Legal text the question needs and we do not hold: something a source "
            "could contain. A fact only the user knows goes in ask_user instead."
        ),
    )
    reported_gap: bool = Field(
        default=False,
        description=(
            "True only when this is a gap a report already stated, copied word for "
            "word from its <gaps>."
        ),
    )


class PointLLM(BaseModel):
    point: str = Field(
        description=(
            "One point the user asks about in this message, as a short phrase. Never a "
            "side issue the user did not raise."
        ),
    )
    query: str = Field(
        default="",
        description=(
            "The <query> in <searched> that asked about this legal question, copied word "
            "for word. Empty when no query did: a query on another question in the same "
            "dispute, or one in a kind of source the point does not live in, does not count."
        ),
    )


class ReadingErrorLLM(BaseModel):
    report: str = Field(description="The report label, for example R1.")
    report_text: str = Field(
        description="The report's words that the full text contradicts, copied exactly.",
    )
    source: str = Field(
        description="The label of the source you read with read_full_text, for example S7.",
    )
    full_text: str = Field(
        description="The full text's words that show what is right, copied exactly.",
    )


class AnalyzerOutputLLM(BaseModel):
    restatement: str = Field(
        description=(
            "The user's actual question in clear Arabic, with every fact the "
            "conversation has established (dates, amounts, type of debt, parties)."
        ),
    )
    points: list[PointLLM] = Field(
        min_length=1,
        description=(
            "Each point the user asks about in this message, with the query that looked "
            "for it. Code checks every query against <searched>: a point without one was "
            "never examined, whatever a source we hold says about it."
        ),
    )
    changes_governing_law: bool = Field(
        default=False,
        description=(
            "True when a fact in the conversation puts the matter under a different "
            "law, version or remedy route than the one the report analysed as its "
            "main case. A closing note on the other case does not count as analysing it."
        ),
    )
    verdict: Verdict
    quotes: list[QuoteLLM] = Field(default_factory=list)
    missing: list[MissingLLM] = Field(default_factory=list)
    ask_user: list[str] = Field(
        default_factory=list,
        description=(
            "Facts only the user can supply that would change the answer. These "
            "are not missing: no search can find them."
        ),
    )
    rationale: str = Field(default="", description="Short reason. Logged, never shown.")


class AnalyzerOutputFullLLM(AnalyzerOutputLLM):
    """The output when ``read_full_text`` is on. Off, the schema stays as it was."""

    reading_errors: list[ReadingErrorLLM] = Field(
        default_factory=list,
        description=(
            "Each place where a full text you read with read_full_text contradicts what "
            "a report says. A detail the report left out is not one. Empty when none."
        ),
    )


# ── The user's files (ARTIFACT_ANALYZER_FILES_ENABLED) ───────────────────────
# Plan analyzer_attachments.md D4/D5. The same fields with wider descriptions, so
# the field names, and the telemetry on them, stay. Off, the classes above are sent.

_QUOTE_SOURCE_FILES = (
    "Where the text is from: a report label (R1), the label of a source you opened "
    "with open_sources (S3), or the label of one of the user's files (F1). Never a "
    "source you did not open."
)
_CHANGES_PICTURE = (
    "True when a fact now known changes the legal picture the report answered as its "
    "main case: which law or version applies, the remedy route, the kind of party, the "
    "kind of instrument or claim, or the stage of the dispute. A closing note on the "
    "other case does not count as analysing it."
)


class QuoteFilesLLM(QuoteLLM):
    source: str = Field(description=_QUOTE_SOURCE_FILES)


class AnalyzerOutputFilesLLM(AnalyzerOutputLLM):
    """The output while the files flag is on."""

    changes_governing_law: bool = Field(default=False, description=_CHANGES_PICTURE)
    quotes: list[QuoteFilesLLM] = Field(default_factory=list)


class AnalyzerOutputFullFilesLLM(AnalyzerOutputFullLLM):
    """``read_full_text`` on and the files flag on."""

    changes_governing_law: bool = Field(default=False, description=_CHANGES_PICTURE)
    quotes: list[QuoteFilesLLM] = Field(default_factory=list)


def output_model(full_text: bool, files_on: bool = False) -> type[AnalyzerOutputLLM]:
    if files_on:
        return AnalyzerOutputFullFilesLLM if full_text else AnalyzerOutputFilesLLM
    return AnalyzerOutputFullLLM if full_text else AnalyzerOutputLLM


# ── Loaded context ───────────────────────────────────────────────────────────


@dataclass
class SearchScope:
    """What one prior search looked for. A report knows only what these reached."""

    #: (where the query searched, its text), in the search's own order. Encoded.
    queries: list[tuple[str, str]] = field(default_factory=list)
    searched_in: list[str] = field(default_factory=list)
    not_searched_in: list[str] = field(default_factory=list)
    #: The sector filter the search ran under. Empty = no filter.
    sectors: list[str] = field(default_factory=list)


@dataclass
class ReportRow:
    """One prior search report, already encoded under وضع السرية."""

    label: str
    item_id: str
    wi_seq: int | None
    title: str
    content_md: str
    describe_query: str
    confidence: str
    gaps: list[str]
    summary: str
    #: None when the search left no record of its queries.
    searched: SearchScope | None = None
    #: The stored search result, loaded once and read again for the sources.
    ura: dict[str, Any] = field(default_factory=dict, repr=False)
    #: Saved reading corrections, rendered (encoded). "" when none.
    corrections: str = ""
    #: The report's words each saved correction shows wrong (encoded). Never quotable.
    corrected_texts: list[str] = field(default_factory=list)
    #: A «بحث شامل»'s merged answer: how many of its reports lend it their search
    #: (``searched`` and ``ura`` are theirs, joined). 0 for any other report.
    merged_searches: int = 0
    #: The merged answer's ``metadata.resolved``: (topic, decision, settled),
    #: encoded. Only on a merged answer.
    settled: list[tuple[str, str, bool]] = field(default_factory=list)


@dataclass
class SourceRow:
    """One source kept by a prior search, cited or not, deduplicated by ref_id."""

    label: str
    ref_id: str
    domain: str
    #: Primary key of the row holding the whole text (see tools.DOMAIN_TABLES).
    open_key: str
    #: How a reply names this source.
    name: str
    #: The reranker-style block the model reads.
    block: str
    #: «ملغي — لم يعد سارياً» when the parent law is repealed, the draft line
    #: («مسودة طرحت للاستطلاع العام — …») when it is a draft, else "".
    status: str = ""
    #: Text kept in the search result, used when the source table cannot be read.
    stored_text: str = ""
    #: Parent law, for the law-change notice. "" for anything but a regulation.
    regulation_id: str = ""
    #: (report label, n) for each report that cited it. Empty = never cited.
    cited_in: list[tuple[str, int]] = field(default_factory=list)
    #: Reports whose search kept this source, newest first.
    report_ids: list[str] = field(default_factory=list)
    #: What the search read: the text the report was written from. Rulings and
    #: services only; never quotable.
    search_view: str = ""
    #: ``services.id`` of a service that has «الدليل الشامل», else "".
    guide_service_id: str = ""

    @property
    def has_guide(self) -> bool:
        return bool(self.guide_service_id)


# ── Call and result ──────────────────────────────────────────────────────────


@dataclass
class AnalyzerCall:
    """Built by code. The router writes none of it (no-describe-query rule)."""

    question: str
    user_id: str
    conversation_id: str
    case_id: str | None = None
    #: Recent chat rows, oldest first, already encoded. May end with ``question``.
    recent_messages: Sequence[Any] = ()
    #: The router's picks, read only above MAX_REPORTS_WITHOUT_PICK reports.
    picked_item_ids: Sequence[str] = ()
    #: The report the router says the message follows up on (``target_wi``). Read
    #: only to tell whether the user points at one report of a «بحث شامل».
    pointed_item_id: str | None = None
    #: True when the planner sent this turn back (D14).
    after_revert: bool = False
    #: Replay only: see the conversation as it stood before this timestamp.
    reports_before: str | None = None
    #: The user's files the analyzer may read (plan analyzer_attachments.md D2/D3):
    #: the small files attached to this message, and the earlier files the router
    #: named in ``attached_wis``. Any id may be passed: the analyzer keeps only the
    #: user's ``kind='attachment'`` items in this conversation. Read only while
    #: ``files_enabled(user_id)``.
    file_item_ids: Sequence[str] = ()
    #: Which of those came with THIS message (the orchestrator knows; the analyzer
    #: cannot: the current row is not in its conversation). Only marks them as new
    #: in <files>. An id here and not in ``file_item_ids`` is read too.
    new_file_item_ids: Sequence[str] = ()
    #: The rendered ``<conversation_memory>`` block, already encoded and escaped.
    #: None = no memory, or the feature is off (agents/utils/shared_context.py).
    conversation_memory_md: str | None = None


@dataclass
class VerifiedQuote:
    """A quote proven to exist in the text the model was given."""

    text: str
    source_name: str
    #: The report it came from, or None for a quote taken from an opened chunk.
    item_id: str | None = None
    ref_id: str | None = None
    #: Repeal line of the parent law, kept with the quote.
    status: str = ""
    #: From a source no report cited: the reply says we found a related source.
    uncited: bool = False
    report_confidence: str | None = None
    #: Set when the words are the report's own, not a law's: the reply must say so.
    report_title: str = ""
    #: The report the answer leans on: the one whose words these are, or the one
    #: whose search found this source. The reply points back to it.
    report_id: str | None = None
    #: Laws behind this quote, for the law-change notice.
    regulation_ids: list[str] = field(default_factory=list)
    #: Where a source quote comes from: the domain and its key (case_ref for a
    #: ruling). Empty for a report's own words.
    domain: str = ""
    open_key: str = ""
    #: Source labels a report sentence cites (D10). Internal: never shown.
    cited_labels: list[str] = field(default_factory=list)

    @property
    def from_file(self) -> bool:
        """The user's own document (``domain == FILE_DOMAIN``): a fact, never law.
        ``source_name`` is the file's title, ``open_key`` its item id; ``item_id``
        and ``report_id`` stay None (no report's words, no report behind it)."""
        return self.domain == FILE_DOMAIN


@dataclass
class ReadingCorrection:
    """A report sentence the full text contradicts, both sides proven verbatim."""

    report_id: str
    #: The report's words, as the model read them (encoded under وضع السرية).
    report_text: str
    #: The full text's words. Read from the source table, so never encoded.
    corrected_text: str
    source_name: str
    domain: str
    open_key: str


class CoveredQuote(BaseModel):
    text: str
    source_name: str


class AnalyzerHandoff(BaseModel):
    """What deep search receives. JSON-safe: it survives a pause and a turn."""

    restatement: str
    covered_quotes: list[CoveredQuote] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)


@dataclass
class AnalyzerResult:
    verdict: Verdict
    restatement: str = ""
    quotes: list[VerifiedQuote] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    #: Facts only the user holds. The responder may ask for one; a search cannot.
    ask_user: list[str] = field(default_factory=list)
    #: The fixed sentence when a quoted law is in transition, else "".
    transition_line: str = ""
    #: Failed or had nothing to read. The caller searches, as it does today.
    degraded: bool = False
    #: What the model said before the rules ran. Telemetry only.
    verdict_before_rules: Verdict | None = None
    #: Points no prior query looked for. Already merged into ``missing``.
    outside_search: list[str] = field(default_factory=list)
    #: Points the user asked about, as the model listed them.
    points_n: int = 0
    #: Verified reading errors. Their full-text side is already in ``quotes``.
    reading_errors: list[ReadingCorrection] = field(default_factory=list)
    reading_errors_dropped: int = 0
    full_read_n: int = 0
    quotes_dropped: int = 0
    reports_n: int = 0
    sources_n: int = 0
    opened_n: int = 0
    #: Every report read, newest first.
    report_ids: list[str] = field(default_factory=list)
    #: The user's files read (with text), and the quotes taken from them.
    files_n: int = 0
    file_quotes_n: int = 0
    #: D5 fired (files flag on): a fact now known changes the legal picture the
    #: report answered, so the verdict is insufficient and the search starts.
    picture_changed: bool = False

    def handoff(self) -> AnalyzerHandoff | None:
        if self.degraded:
            return None
        # A changed picture: what the report quoted was written for the other one,
        # and "established" would carry it over. Only the user's facts stay.
        quotes = [q for q in self.quotes if q.from_file] if self.picture_changed else self.quotes
        return AnalyzerHandoff(
            restatement=self.restatement,
            covered_quotes=[
                CoveredQuote(
                    text=q.text,
                    source_name=FILE_SOURCE_AR.format(title=q.source_name) if q.from_file else q.source_name,
                )
                for q in quotes
            ],
            missing=list(self.missing),
        )
