"""Contracts of the search assessor (.claude/plans/search_assessor_threads.md §6).

The model returns :class:`AssessorOutput`, the same fields in both modes:

- ``search`` mode — one deep-search report (ordinary, or one search inside a
  «بحث شامل»: no difference, D15): the request, the threads this report dealt with,
  up to 5 follow-up questions (D12);
- ``merge`` mode — the whole «بحث شامل» after its merger: every thread of the map,
  the questions merged and cleaned, up to searches × 4 (D13).

Scale (D3): 1 لم يُبحث · 2 بُحث ولم يوجد ما يجيب · 3 قاعدة عامة فقط ·
4 مُجاب مع أمر واحد غير مؤكد · 5 محسوم. Lean (D4) and what would close it (D5) are
separate fields.

Model text is in the turn's encoded (masked) space; the runner decodes before
storing (store-real invariant).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

from pydantic import BaseModel, Field

Mode = Literal["search", "merge"]
Lean = Literal["for", "against", "mixed", "unclear"]
ClosesWith = Literal["search", "exact_text", "user", "nothing"]
QuestionKind = Literal["fact", "ocr", "fork", "priority", "document"]
#: The kinds whose answer is one of a few choices: they always carry ``options``.
CHOICE_KINDS = frozenset({"ocr", "fork", "priority"})
#: The kinds the user answers by typing (fact) or attaching (document): no options.
NO_CHOICE_KINDS = frozenset({"fact", "document"})

#: D12 — every search, ordinary or inside a «بحث شامل».
MAX_QUESTIONS_SEARCH = 5
#: D13 — merge mode keeps at most this many per search.
MERGE_QUESTIONS_PER_SEARCH = 4
#: The sheet shows at most 3 choices; «أخرى» and «تخطي» are added by the client.
MAX_OPTIONS = 3
#: D26 — only حاسم (3) and مهم (2) are kept; code drops تكميلي (1).
MIN_PRIORITY_KEPT = 2
#: At most this many `document` questions per report (offline v4, 2026-12-09: one
#: report asked for three papers at once and the user said they were already sent).
MAX_DOCUMENT_QUESTIONS = 2
#: The id a question uses when it is about the user's request itself.
REQUEST_ID = "request"

SCORE_AR: dict[int, str] = {
    1: "لم يُبحث",
    2: "بُحث ولم يوجد ما يجيب",
    3: "قاعدة عامة فقط",
    4: "مُجاب مع أمر واحد غير مؤكد",
    5: "محسوم",
}
#: A question's priority (assessor-v3): what its answer would change.
PRIORITY_AR: dict[int, str] = {3: "حاسم", 2: "مهم", 1: "تكميلي"}
LEAN_AR: dict[str, str] = {"for": "لصالح الموكّل", "against": "ضد الموكّل", "mixed": "مختلط", "unclear": "غير واضح"}


# --------------------------------------------------------------------------- model output
# No class docstrings on the model-facing classes on purpose: pydantic would put
# them in the schema the model reads. Assessed = how settled one point is (the
# request, or one thread). DroppedQuestion = merge mode only, kept for our review.


class Assessed(BaseModel):
    score: int = Field(..., ge=1, le=5, description="1–5 on the scale in the instructions.")
    lean: Lean = Field(..., description="for | against | mixed | unclear — relative to the client.")
    finding: str = Field(
        "",
        description="What was established, one Arabic line, no citations. Empty only at score 1–2.",
    )
    missing: str = Field(
        "",
        description="The one thing that keeps it from 5, one Arabic line. Empty at score 5.",
    )
    closes_with: ClosesWith = Field(..., description="search | exact_text | user | nothing")
    search_hint: str = Field(
        "",
        description="Only when closes_with = search: the missing point a narrow search should aim at.",
    )


class ThreadAssessment(Assessed):
    thread: str = Field(..., description="The thread id exactly as given (T1, T2 …).")


class Choice(BaseModel):
    label: str = Field(..., description="The choice, a few Arabic words.")
    description: str = Field("", description="One short Arabic line saying what this choice means for the case.")


class FollowUpQuestion(BaseModel):
    text: str = Field(..., description="The question to the user, in Arabic, short.")
    why_open: str = Field(
        ...,
        description="One Arabic line: why the request, the report, the memory and the file summaries do not already answer it.",
    )
    kind: QuestionKind = Field(..., description="fact | ocr | fork | priority | document")
    priority: int = Field(
        ...,
        ge=1,
        le=3,
        description="1–3 on the priority scale in the instructions: 3 = the answer changes the outcome of the request.",
    )
    thread: Optional[str] = Field(
        None,
        description='A thread id (T2), "request" for the user\'s request, or null for a priority question.',
    )
    options: list[Choice] = Field(
        default_factory=list,
        description="2–3 choices — required for fork, ocr and priority. Empty for fact and document.",
    )
    document: str = Field(
        "",
        description="Only for kind document: the paper asked for, by name (e.g. «صك الحكم بعدم الاختصاص»).",
    )
    asked_by: list[str] = Field(
        default_factory=list,
        description="Merge mode only: the searches that asked it (S1, S2 …). Empty in search mode.",
    )


class DroppedQuestion(BaseModel):
    asked_by: str = Field(..., description="The search that asked it (S1 …).")
    text: str
    reason: Literal["answered", "duplicate"]
    answered_by: str = Field(
        "",
        description='The search that answered it (S2 …) or "merger"; for a duplicate, the search whose wording was kept.',
    )


class AssessorOutput(BaseModel):
    request: Assessed = Field(..., description="The user's request for this search (merge mode: the «بحث شامل»).")
    threads: list[ThreadAssessment] = Field(default_factory=list)
    questions: list[FollowUpQuestion] = Field(default_factory=list)
    closed_questions: list[str] = Field(
        default_factory=list,
        description="Ids (Q1, Q2 …) from <open_questions> that the request, the report or the memory now answers.",
    )
    dropped_questions: list[DroppedQuestion] = Field(
        default_factory=list, description="Merge mode only. Empty in search mode."
    )


# --------------------------------------------------------------------------- input (built by code)


@dataclass
class ThreadCard:
    """One thread as the assessor sees it: an angle of a map + its current row."""

    id: str                    # "T3" — numbered across the conversation's maps
    map_id: str
    seq: int
    title: str
    kind: str                  # strengthen | attack | answer
    side: str                  # «لصالح الموكّل» / «لصالح {party}» / ""
    argument: str = ""
    legal_question: str = ""
    weakness: str = ""
    ocr_suspect: bool = False
    score: int = 1
    lean: str = ""
    left_out: str = ""         # merge mode: the planner's reason for leaving it out


@dataclass
class OpenQuestion:
    """A question already put to the user in this conversation (a
    ``conversation_questions`` row), as the next assessment sees it."""

    label: str                 # "Q1" — what the model reads and returns in closed_questions
    question_id: str
    text: str
    status: str                # open | pending | answered
    answer: str = ""           # answered only: what the user said (choice / text / a file)


@dataclass
class SearchAssessment:
    """One search's assessment as merge mode reads it (encoded text)."""

    label: str                 # "S1"
    item_id: str
    title: str
    output: AssessorOutput


@dataclass
class AssessorInput:
    """Everything one run needs. Text is ENCODED (masked) — what the model reads."""

    mode: Mode
    conversation_id: str
    user_id: str
    item_id: str               # the report (search) or the merged item (merge)
    request: str
    report: str                # search: the report · merge: the merged answer
    message_id: Optional[str] = None
    case_id: Optional[str] = None
    report_title: str = ""
    gaps: list[str] = field(default_factory=list)
    threads: list[ThreadCard] = field(default_factory=list)
    file_summaries: list[tuple[str, str]] = field(default_factory=list)   # (title, summary)
    memory_md: str = ""
    open_questions: list[OpenQuestion] = field(default_factory=list)
    #: False for a search inside a «بحث شامل»: its questions are the merge's input,
    #: never shown to the user (D30), so no ``conversation_questions`` rows.
    shown: bool = True
    # merge mode
    merger_scores: list[dict] = field(default_factory=list)   # angle_status, angle ids → thread ids
    settled: list[dict] = field(default_factory=list)          # metadata.resolved
    assessments: list[SearchAssessment] = field(default_factory=list)

    @property
    def thread_ids(self) -> list[str]:
        return [t.id for t in self.threads]

    @property
    def search_labels(self) -> list[str]:
        return [a.label for a in self.assessments]

    @property
    def max_questions(self) -> int:
        if self.mode == "merge":
            return MERGE_QUESTIONS_PER_SEARCH * max(1, len(self.assessments))
        return MAX_QUESTIONS_SEARCH


@dataclass
class AssessorResult:
    """What a run returns. ``output`` is in the ENCODED space (merge mode reads it);
    the stored row is decoded. ``ok`` = an assessment was produced and stored."""

    ok: bool
    item_id: str
    mode: Mode
    output: Optional[AssessorOutput] = None
    error: str = ""
    threads_written: int = 0
    #: The ``conversation_questions`` rows written (REAL text) — what the reply shows.
    question_rows: list[dict] = field(default_factory=list)


__all__ = [
    "Assessed",
    "AssessorInput",
    "AssessorOutput",
    "AssessorResult",
    "CHOICE_KINDS",
    "Choice",
    "ClosesWith",
    "DroppedQuestion",
    "FollowUpQuestion",
    "LEAN_AR",
    "Lean",
    "MAX_OPTIONS",
    "MAX_QUESTIONS_SEARCH",
    "MERGE_QUESTIONS_PER_SEARCH",
    "MAX_DOCUMENT_QUESTIONS",
    "MIN_PRIORITY_KEPT",
    "Mode",
    "NO_CHOICE_KINDS",
    "OpenQuestion",
    "PRIORITY_AR",
    "QuestionKind",
    "REQUEST_ID",
    "SCORE_AR",
    "SearchAssessment",
    "ThreadAssessment",
    "ThreadCard",
]
