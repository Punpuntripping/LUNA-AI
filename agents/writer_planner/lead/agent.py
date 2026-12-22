"""The writer planner that owns all writing: the agent and the checks its output
must pass before anything runs (writer_lead_drafts.md §3.3, §3.5)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from pydantic_ai import Agent, DeferredToolRequests, ModelRetry, RunContext, ToolOutput

from agents.tool_repository.add_user_template import register_add_user_template
from agents.tool_repository.unfold_workspace_item import register_unfold_workspace_item
from agents.utils.agent_models import get_agent_model
from agents.writer.drafts import find_draft

from ..deps import WriterPlannerDeps
from ..tools import register_present_plan
from .models import AskWriterQuestions, WriterLeadDecision
from .prompts import LeadContext, build_lead_instructions, lead_system_prompt

logger = logging.getLogger(__name__)

SLOT = "writer_lead"


@dataclass
class WriterLeadDeps(WriterPlannerDeps):
    lead: LeadContext = field(default_factory=LeadContext)
    #: The preview lock keeps applying to what the planner reads (None = off or paid).
    wi_lock_policy: object | None = None

    def draft_id(self, alias: str | None) -> str | None:
        """A draft of THIS user and conversation, from its alias; else None."""
        item_id = self.resolve_wi_alias(alias or "")
        draft = find_draft(self.lead.threads, item_id)
        return draft.item_id if draft else None

    def editable_id(self, alias: str | None) -> str | None:
        """A draft, or a note of this conversation (a change to it starts a document)."""
        item_id = self.resolve_wi_alias(alias or "")
        if item_id and any(str(v.item_id) == item_id and v.kind == "note" for v in self.prior_artifacts):
            return item_id
        return self.draft_id(alias)


def _known(deps: WriterLeadDeps) -> str:
    return ", ".join(d.alias for t in deps.lead.threads for d in t.drafts) or "none"


def check_questions(deps: WriterLeadDeps, out: AskWriterQuestions) -> None:
    ctx = deps.lead
    if ctx.questions_spent and not (ctx.pending_how == "typed" and out.new_request):
        raise ModelRetry("The one round of questions for this request is spent. Decide now with the safest reading.")
    if out.target_wi and deps.editable_id(out.target_wi) is None:
        raise ModelRetry(f"{out.target_wi} is not a written draft here. Drafts: {_known(deps)}.")
    for q in out.questions:
        if q.reuse:
            if unanswered_row(ctx.unanswered, q.reuse) is None:
                raise ModelRetry(f"{q.reuse} is not in <unanswered_questions>. Write the question instead.")
        elif not q.text.strip():
            raise ModelRetry("Every question needs its text, or reuse.")


def unanswered_row(rows: list[dict], alias: str) -> dict | None:
    number = alias.strip().upper().removeprefix("Q-")
    if not number.isdigit() or not 1 <= int(number) <= len(rows):
        return None
    return rows[int(number) - 1]


def check_decision(deps: WriterLeadDeps, d: WriterLeadDecision) -> None:
    """Raise ``ModelRetry`` for a decision that cannot be carried out as given."""
    ctx = deps.lead
    if d.action == "handback" and not ctx.can_handback:
        raise ModelRetry("You cannot hand this message back. Carry it out, or answer it.")
    if ctx.pending_how in ("sheet", "write_now") and d.action not in ("write", "edit", "summarize"):
        raise ModelRetry("The user answered so that the request is carried out now: write, edit or summarize.")
    if ctx.pending_how == "typed" and d.action in ("write", "edit", "summarize") and d.answers_pending is None:
        raise ModelRetry("Set answers_pending: does this message answer <pending_request>, or ask for something else?")
    if d.action in ("edit", "summarize") and deps.editable_id(d.target_wi) is None:
        raise ModelRetry(f"{d.action} needs target_wi: a written draft. Drafts: {_known(deps)}.")
    if d.action == "open_draft" and deps.draft_id(d.target_wi) is None:
        raise ModelRetry(f"open_draft needs target_wi. Drafts: {_known(deps)}.")
    if d.action == "answer" and not d.reply_ar.strip():
        raise ModelRetry("answer needs reply_ar.")
    if d.action == "write":
        if not d.jobs:
            raise ModelRetry("write needs one job, or two when the user asked for two documents.")
        for job in d.jobs:
            if job.based_on and deps.editable_id(job.based_on) is None:
                raise ModelRetry(f"based_on {job.based_on} is not a written draft. Drafts: {_known(deps)}.")
            if not job.based_on and not ctx.plan_settled:
                raise ModelRetry(
                    "A brand-new document needs an approved plan first: call present_plan_for_approval. "
                    "If this is a rewrite, an expansion or a section of a written draft, set based_on."
                )


def create_writer_lead(*, completion_search: bool = False) -> Agent:
    system_prompt = None
    if completion_search:
        try:
            system_prompt = lead_system_prompt(True)
        except Exception:  # noqa: BLE001
            logger.error("writer lead: the lookup passage could not be placed — tool left out", exc_info=True)
            completion_search = False
    agent: Agent = Agent(
        get_agent_model(SLOT),
        name=SLOT,
        deps_type=WriterLeadDeps,
        output_type=[
            ToolOutput(WriterLeadDecision, name="writer_decision", description="The final decision of this turn."),
            ToolOutput(
                AskWriterQuestions, name="ask_writer_questions",
                description="Put 1–3 short questions to the user before writing. Ends the turn.",
            ),
            DeferredToolRequests,
        ],
        instructions=system_prompt or lead_system_prompt(),
        retries=2,
        output_retries=4,
    )

    @agent.instructions
    def _turn(ctx: RunContext[WriterLeadDeps]) -> str:
        return build_lead_instructions(ctx.deps, ctx.deps.lead)

    @agent.output_validator
    def _check(ctx: RunContext[WriterLeadDeps], out):
        if isinstance(out, AskWriterQuestions):
            check_questions(ctx.deps, out)
        elif isinstance(out, WriterLeadDecision):
            check_decision(ctx.deps, out)
        return out

    register_present_plan(agent)
    register_add_user_template(agent)
    register_unfold_workspace_item(agent)
    if completion_search:
        from agents.tool_repository.completion_search_tool import register_completion_search

        register_completion_search(agent, "writer_planner")
    return agent


__all__ = [
    "SLOT", "WriterLeadDeps", "check_decision", "check_questions", "create_writer_lead", "unanswered_row",
]
