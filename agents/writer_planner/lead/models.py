"""What the writer planner decides when it owns all writing
(writer_lead_drafts.md §3.3): one action, naming its target draft."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from agents.writer.models import CaseParty, WriterSubtype

from ..models import PlannerDecision, PlannerRole

Action = Literal["write", "edit", "summarize", "copy_section", "open_draft", "answer", "handback"]
Before = Literal["summarize", "expand", "rewrite", "edit", "new_document"]
MAX_JOBS = 2
MAX_QUESTIONS = 3
MAX_CHOICES = 3


class WriterJob(BaseModel):
    """One document for one writer. Always a new document; nothing is replaced."""

    intent_ar: str = Field(description=(
        "What this document is, one paragraph. The user's own message reaches the writer "
        "word for word beside it, so state the task; never restate or soften their words."
    ))
    subtype: WriterSubtype = Field(description="The document type.")
    based_on: str | None = Field(default=None, description=(
        "The written draft this one is built on (\"WI-n\" from <drafts>): a rewrite, an expansion, "
        "or one section taken out on its own. Null for a brand-new document."
    ))
    scope: Literal["whole", "section_only"] = Field(default="whole", description=(
        "section_only = the new document holds ONLY the part of the old one the user asked for, changed "
        "as they asked. An unchanged part is copy_section, not a job. "
        "whole = the full document."
    ))
    change_label: str = Field(default="", description=(
        "With based_on: what differs from the old draft, 2–5 Arabic words, e.g. «توسيع قسم التأخير»، "
        "«إعادة صياغة»."
    ))
    plan_md: str = Field(default="", description=(
        "New document: the plan the user approved, with their changes. With based_on: which parts "
        "change and how, and which parts must stay as they are."
    ))
    parties: list[CaseParty] = Field(default_factory=list, description="Each named party with its role.")
    selected_wis: list[str] = Field(default_factory=list, description=(
        "Items the writer must read, as \"WI-n\". The draft in based_on and its research are added by "
        "the system: do not list them."
    ))
    role_assignments: dict[str, PlannerRole] = Field(
        default_factory=dict, description="\"WI-n\" → template / source / reference, for every selected item.",
    )
    chosen_template: str | None = Field(default=None, description="\"TPL-n\" from <templates_catalog>, or null.")

    def decision(self) -> PlannerDecision:
        """The shape the package builder and the reply writer already take."""
        return PlannerDecision(
            parties=self.parties, intent_ar=self.intent_ar, subtype=self.subtype,
            edit_mode="revise" if self.based_on and self.scope == "whole" else "fresh",
            plan_md=self.plan_md, selected_wis=self.selected_wis,
            role_assignments=self.role_assignments, chosen_template=self.chosen_template,
        )


class WriterLeadDecision(BaseModel):
    """The one thing this turn does."""

    action: Action = Field(description=(
        "write = a new document by a writer (new, rewritten, expanded, or one section on its own AND changed). "
        "copy_section = one or more sections of a draft as a document of their own, word for word. "
        "edit = a small change to a written draft. summarize = a shorter version of the whole draft. "
        "open_draft = show a draft that exists. answer = explain a written document or answer about "
        "the drafts, in text. handback = this message is not about writing or a written document."
    ))
    target_wi: str | None = Field(default=None, description=(
        "edit / summarize / copy_section / open_draft (and answer, when about one draft): the draft, \"WI-n\"."
    ))
    change_label: str = Field(default="", description=(
        "edit / summarize / copy_section: what changed, 2–5 Arabic words shown on the draft, e.g. «ملخّصة إلى النصف»، "
        "«نقل المواد إلى نهاية القسم»."
    ))
    keep_unchanged: str = Field(default="", description=(
        "edit: where the change goes and what must stay exactly as it is. Add nothing the user did not ask for."
    ))
    copy_headings: list[str] = Field(default_factory=list, max_length=10, description=(
        "copy_section: the headings of the sections to copy, exactly as the draft writes them."
    ))
    target_percent: int | None = Field(default=None, ge=5, le=95, description=(
        "summarize: the share of the current length to keep («النصف» → 50, «الثلث» → 33)."
    ))
    target_words: int | None = Field(default=None, ge=20, description="summarize: a word count the user named.")
    target_chars: int | None = Field(default=None, ge=100, description="summarize: a character count the user named.")
    jobs: list[WriterJob] = Field(default_factory=list, max_length=MAX_JOBS, description=(
        "write: ONE job. Two only when the message itself asks for two documents or two versions."
    ))
    reply_ar: str = Field(default="", description="answer / open_draft: the reply to the user.")
    answers_pending: bool | None = Field(default=None, description=(
        "Required when <pending_request> says the user typed: true when their message answers the open "
        "questions or says to go on with that request; false when it is a different request."
    ))
    notes_md: str | None = Field(default=None, description=(
        "Your notes for the next turns of this conversation: what was written, what the user insisted on, "
        "what is open. Leave out the length, tone and what-to-keep choices of a finished request. Replaces the notes shown in <your_notes>. Null keeps them."
    ))
    rationale: str = Field(default="", description="One line, for the logs.")

    def tracking_output(self) -> dict:
        return {
            "action": self.action, "target_wi": self.target_wi, "jobs": len(self.jobs),
            "job_subtypes": [j.subtype for j in self.jobs], "based_on": [j.based_on for j in self.jobs],
            "reply_chars": len(self.reply_ar or ""), "target_percent": self.target_percent,
        }


class QuestionChoice(BaseModel):
    label: str = Field(max_length=300, description="A short choice in Arabic, taken from the document.")
    description: str = Field(default="", description="Optional: one short line under it.")


class WriterQuestion(BaseModel):
    reuse: str | None = Field(default=None, description=(
        "\"Q-n\" from <unanswered_questions> to put that question again as it is; leave the rest empty."
    ))
    text: str = Field(default="", description="The question, in Arabic, one thing only.")
    options: list[QuestionChoice] = Field(default_factory=list, max_length=MAX_CHOICES)
    multi: bool = Field(default=False, description="True when several choices can apply together.")
    why_open: str = Field(default="", description="Why the document depends on it. Not shown to the user.")


class AskWriterQuestions(BaseModel):
    """Put 1–3 short questions to the user before writing. Ends the turn."""

    before: Before = Field(description="What the answers are needed for.")
    target_wi: str | None = Field(default=None, description="The draft it is about, \"WI-n\"; null for a new document.")
    questions: list[WriterQuestion] = Field(min_length=1, max_length=MAX_QUESTIONS)
    intro_ar: str = Field(default="", description="One short Arabic sentence shown above the questions.")
    new_request: bool = Field(default=False, description=(
        "True only when <pending_request> is shown and this message is a different request, not an answer to it."
    ))

    def tracking_output(self) -> dict:
        return {"action": "ask", "before": self.before, "questions": len(self.questions)}


__all__ = [
    "Action", "AskWriterQuestions", "Before", "MAX_CHOICES", "MAX_JOBS", "MAX_QUESTIONS",
    "QuestionChoice", "WriterJob", "WriterLeadDecision", "WriterQuestion",
]
