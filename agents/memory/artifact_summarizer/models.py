"""Input / output contracts for the artifact_summarizer agent.

The agent's audience is **other agents** (router, planner, follow-up turns),
not the end user. Output is a single Arabic markdown blob telling the next
agent what this workspace item covers and what it does NOT cover — so the
downstream decision (re-query, route elsewhere, stop) can be made without
re-reading the full ``content_md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field, field_validator


@dataclass
class ArtifactSummaryInput:
    """Everything the summarizer needs.

    These map 1:1 to the three ``workspace_items`` columns the agent
    reads (post-Window-D-v2):

    - ``title``           → ``workspace_items.title``
    - ``describe_query``  → ``workspace_items.describe_query`` — the
      router-written description of the question the artifact answers
      (migration 038). NOT the user's raw chat message.
    - ``content_md``      → ``workspace_items.content_md`` — the full body.

    ``kind`` is passed as context only (lets the prompt set tone for e.g.
    ``compose_document`` vs ``agent_search``), not branched on. The agent
    picks whatever output shape best conveys coverage.
    """

    describe_query: str
    content_md: str
    title: str
    kind: str = "agent_search"
    #: Only for a merged «بحث شامل» answer (``metadata.subtype='extended_synthesis'``):
    #: the title of each report it merged (never its WI-n), in WI order
    #: (``agents.memory.summarize._merged_report_lines``). Empty for every other item,
    #: and then the user message is byte-identical to before.
    merged_reports: list[str] = field(default_factory=list)
    #: The rendered ``<conversation_memory>`` block, encoded and escaped, or None.
    conversation_memory_md: str | None = None


class ArtifactSummaryLLMOutput(BaseModel):
    """The structured output the LLM is asked to produce.

    Single semantic field: ``summary_md``. Wrapping it in a Pydantic model
    (rather than ``output_type=str``) gives pydantic_ai a clean schema to
    enforce, avoids accidental whitespace/quote-wrapping, and leaves room to
    add fields later without breaking the wire format.
    """

    summary_md: str = Field(
        description=(
            "Arabic markdown summary written for downstream AGENTS — describes "
            "what the artifact covers and what it does NOT cover."
        ),
    )


class ArtifactSummaryOutput(BaseModel):
    """Final output returned by the runner to callers (orchestrator)."""

    summary_md: str
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_reasoning: int = 0
    tokens_cached: int = 0
    model_used: str = ""
    fallback_used: bool = False


# ---------------------------------------------------------------------------
# Attachment flow — kind='attachment' (OCR-extracted uploaded documents).
#
# Same agent settings as the generic flow; only the system prompt and this
# output type differ. The attachment flow produces a grounded title (the raw
# filename is rarely descriptive) AND a context-aware summary.
# ---------------------------------------------------------------------------


#: What an uploaded document IS — one label per attachment, picked by the
#: attachment flow and stored in ``workspace_items.metadata.doc_type``. The set
#: was drawn from the summaries of 162 real uploads (2026-10-25); the prompt
#: (``SYSTEM_PROMPT_ATTACHMENT_AR``) defines each label.
DocType = Literal[
    "judgment",          # حكم / صك قضائي
    "hearing_minutes",   # محضر / ضبط جلسة
    "claim",             # صحيفة دعوى / لائحة اعتراضية
    "memo",              # مذكرة جوابية / دفاع / إيضاحية
    "contract",          # عقد
    "chat",              # محادثة (واتساب ونحوه)
    "letter",            # خطاب / إنذار / إشعار / تظلم
    "financial",         # إيصال / كشف حساب / مخالصة / سند قبض
    "official_record",   # صك ملكية / وكالة / حصر ورثة / شهادة رسمية
    "expert_report",     # تقرير خبير
    "statement",         # إقرار / شهادة شاهد
    "user_notes",        # ما أعدّه المستخدم لقضيته: جدول أدلة، بيان وقائع
    "reference",         # نص نظامي / مادة علمية / مقال
    "other",
    "corrupted",         # ملف تالف: نصه المستخرج مشوّه كله فلا يُقرأ منه شيء
]
DOC_TYPES: tuple[str, ...] = get_args(DocType)

#: The label for an upload whose extracted text is garbled throughout (owner
#: 2026-12-10, convo 71f57f5c: a judgment read from a broken PDF text layer came
#: out as reversed letters and control characters). Such a file never reaches the
#: segmenter, the angle mapper or the citation pins, and the router tells the user
#: it could not be read (``agents/utils/router_context_render.py``).
CORRUPTED_DOC_TYPE = "corrupted"


def is_corrupted_doc_type(value: Any) -> bool:
    """``metadata.doc_type`` marks a fully corrupted upload."""
    return str(value or "").strip().lower() == CORRUPTED_DOC_TYPE


def metadata_is_corrupted(metadata: Any) -> bool:
    """A row's ``metadata`` (a dict, or anything else) marks a fully corrupted upload."""
    return isinstance(metadata, dict) and is_corrupted_doc_type(metadata.get("doc_type"))


@dataclass
class AttachmentSummaryInput:
    """Everything the attachment-flow summarizer needs.

    - ``filename``             → ``workspace_items.title`` (raw upload name).
    - ``content_md``           → ``workspace_items.content_md`` — the OCR text.
    - ``conversation_context`` → a small pre-rendered blob of conversation
      context (recent messages and/or the latest ``convo_context`` summary),
      loaded by ``agents/memory/summarize.py``. Empty when unavailable.
    """

    filename: str
    content_md: str
    conversation_context: str = ""
    #: The rendered ``<conversation_memory>`` block, encoded and escaped, or None.
    conversation_memory_md: str | None = None


class AttachmentSummaryLLMOutput(BaseModel):
    """Structured output the LLM produces for an attachment item.

    Carries both a grounded ``title`` and a context-aware ``summary_md``.
    ``context_link`` is an optional standalone restatement of how the
    document relates to the conversation — when the model leaves it empty the
    relation is expected to already live inside ``summary_md``.
    """

    title: str = Field(
        description=(
            "Short, grounded Arabic title derived from the document's actual "
            "content — NOT the raw filename. Names the document's type and "
            "subject (e.g. عقد إيجار تجاري، صحيفة دعوى، حكم ابتدائي)."
        ),
    )
    summary_md: str = Field(
        description=(
            "Arabic markdown summary written for downstream AGENTS — describes "
            "what the document contains AND how it relates to the user's / "
            "conversation's context."
        ),
    )
    context_link: str = Field(
        default="",
        description=(
            "Optional standalone Arabic sentence on how the document relates "
            "to the conversation. May be empty when the relation is already "
            "covered inside summary_md."
        ),
    )
    doc_type: DocType = Field(
        default="other",
        description=(
            "What the document IS — exactly one label from the list in the "
            "instructions (judgment, contract, chat, …)."
        ),
    )

    @field_validator("doc_type", mode="before")
    @classmethod
    def _v_doc_type(cls, v: Any) -> str:
        """Lenient: a stray label (``"Judgment"``, ``"court_judgment"``) must
        not fail validation — with ``retries=1`` and no output fallback, two
        misses would cost the whole attachment summary. Unknown → ``"other"``.
        """
        label = str(v or "").strip().lower()
        return label if label in DOC_TYPES else "other"


class AttachmentSummaryOutput(BaseModel):
    """Final attachment-flow output returned by the runner to callers.

    ``doc_type`` is ``""`` when the LLM produced no label (empty content, a
    failed call) — the persist step then leaves ``metadata.doc_type`` unset.
    """

    title: str
    summary_md: str
    context_link: str = ""
    doc_type: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_reasoning: int = 0
    tokens_cached: int = 0
    model_used: str = ""
    fallback_used: bool = False
