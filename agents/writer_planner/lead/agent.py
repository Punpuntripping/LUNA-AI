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
    check_open_draft(deps, out.target_wi)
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


def check_open_draft(deps: WriterLeadDeps, *aliases: str | None) -> None:
    """The draft on screen is the one a request is about, unless the user named
    another. Said once; the model's second answer stands."""
    ctx = deps.lead
    open_draft = find_draft(ctx.threads, ctx.open_item_id)
    chosen = [i for i in (deps.editable_id(a) for a in aliases if a) if i]
    if open_draft is None or ctx.open_reminded or not chosen or open_draft.item_id in chosen:
        return
    if ctx.pending is not None and ctx.pending.target_item_id in chosen:
        return  # the request was made about that draft, whatever is open now
    ctx.open_reminded = True
    raise ModelRetry(
        f"{open_draft.alias} (المسودة {open_draft.no}) is open on the user's screen, and you chose another draft. "
        "Use the open one, unless the user's own words in this message name the other."
    )


#: The actions that carry a request out.
_WORK = ("write", "edit", "summarize", "copy_section")


def check_copy(deps: WriterLeadDeps, d: WriterLeadDecision) -> None:
    """Every heading must be one of the draft's."""
    from agents.artifact_editor.copy_section import cut_sections, heading_list
    from agents.artifact_editor.summarize import _fetch_source
    from backend.app.services.masking_service import decode_for_persist, encode_active

    source = _fetch_source(deps.supabase, deps.editable_id(d.target_wi), deps.user_id, deps.conversation_id)
    md = (source or {}).get("content_md") or ""
    if d.copy_headings and cut_sections(md, [decode_for_persist(h) for h in d.copy_headings]):
        return
    known = encode_active("\n".join(f"- {h}" for h in heading_list(md))) or "(none)"
    raise ModelRetry(
        "copy_section needs copy_headings, each naming one heading of the draft. Its headings:\n" + known
        + "\nIf the part has no heading of its own, use write with scope section_only."
    )


def check_decision(deps: WriterLeadDeps, d: WriterLeadDecision) -> None:
    """Raise ``ModelRetry`` for a decision that cannot be carried out as given."""
    ctx = deps.lead
    if d.action == "handback" and not ctx.can_handback:
        raise ModelRetry("You cannot hand this message back. Carry it out, or answer it.")
    if ctx.pending_how in ("sheet", "write_now") and d.action not in _WORK:
        raise ModelRetry("The user answered so that the request is carried out now: write, edit or summarize.")
    if ctx.pending_how == "typed" and d.action in _WORK and d.answers_pending is None:
        raise ModelRetry("Set answers_pending: does this message answer <pending_request>, or ask for something else?")
    if d.action in ("edit", "summarize", "copy_section") and deps.editable_id(d.target_wi) is None:
        raise ModelRetry(f"{d.action} needs target_wi: a written draft. Drafts: {_known(deps)}.")
    if d.action in ("edit", "summarize", "copy_section"):
        check_open_draft(deps, d.target_wi)
    if d.action == "copy_section":
        check_copy(deps, d)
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
        check_open_draft(deps, *(job.based_on for job in d.jobs))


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
    "SLOT", "WriterLeadDeps", "check_decision", "check_open_draft", "check_questions", "create_writer_lead", "unanswered_row",
]
