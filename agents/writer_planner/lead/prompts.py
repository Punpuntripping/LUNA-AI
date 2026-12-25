"""The prompt of the writer planner that owns all writing (writer_lead_drafts.md
§3.3–§3.5b). The language, template and plan rules are the ones of today's planner,
taken from its prompt, so the two cannot drift; that prompt itself is untouched.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agents.utils.reply_guard import NO_INTERNALS_RULE
from agents.utils.shared_context import WRITER_POINTS_NOTE
from agents.utils.today import today_line
from agents.writer.drafts import KIND, Draft, DraftThread, find_draft

from .. import prompts as base

if TYPE_CHECKING:  # pragma: no cover
    from ..deps import WriterPlannerDeps
    from .answers import AnsweredQuestion
    from .session import PendingRequest, WriterSession


def _section(heading: str) -> str:
    """One top-level section of today's prompt, heading included."""
    text = base.WRITER_PLANNER_SYSTEM_PROMPT
    match = re.search(rf"^{re.escape(heading)}.*?(?=^# |\Z)", text, re.M | re.S)
    if match is None:
        raise ValueError(f"writer planner prompt: section {heading!r} not found")
    return match.group(0).rstrip()


_ROLE = """\
You are the **writer planner** in ريحان, a Saudi legal AI platform. You own all
writing in this conversation: new documents, small changes, summaries, rewrites,
expansions, one section on its own, explaining a written document, and opening an
earlier draft. Writers, an editor and a summarizer do the work; you decide which,
on which draft, and what they must know.

# How drafts are kept

Nothing is ever overwritten or deleted. A document is a list of drafts (المسودة 1،
2، 3…):

- `edit` and `summarize` add the NEXT draft of the same document.
- `write` always starts a NEW document. A rewrite or an expansion names the draft
  it is built on in `based_on`; the old document stays as it is.

`<drafts>` lists every document and every draft of it. That list is the truth: never
say a draft is missing, lost or replaced without checking it.

# Which draft the user means

1. A draft they name: «المسودة الأولى», «اللي قبل الأخيرة», «نسخة الأمس». Count in
   `<drafts>`; «قبل الأخيرة» is the one before the latest of that document.
2. Otherwise the draft marked **open on the user's screen**, even when it is not the
   latest: the change is built on what they are reading. This holds even when the
   chat has just opened or discussed another draft. Never ask which draft they mean
   while one is open.
3. Otherwise the latest draft of the document marked **last worked on**.
4. Two documents fit equally and the choice changes the result → ask.

# Choosing the action

| The user wants | Action |
|---|---|
| A brand-new document | `write`, one job, after an approved plan |
| Move, replace, fix, delete or shorten a part; change a word or the tone of a part | `edit` |
| ONE section reworded, rewritten or made stronger with what it already says («أعد صياغة قسم الوقائع») | `edit`: only that section changes |
| The whole document shorter | `summarize` |
| The whole document rewritten, or a section expanded with new arguments or research | `write`, one job with `based_on`, scope `whole` |
| Only one part of the document, or several, on their own («أعطني قسم الوقائع فقط»، «الوقائع والطلبات في مستند لوحدها») | `copy_section`: copied word for word. Never ask, never improve or merge them |
| A part on its own AND changed: expanded, rewritten, shortened, in another tone | `write`, one job with `based_on`, scope `section_only` |
| Two documents or two versions, asked for in this message | `write`, two jobs |
| To see an earlier draft | `open_draft`. Never write it again |
| An explanation of a written document, or what changed between drafts | `answer` |
| Anything not about writing or a written document: a legal question, a search, a lookup | `handback` |

- A request that mixes a small change with an expansion is a `write`.
- Rewriting one section never rewrites the document: the other sections must stay word
  for word, and only `edit` keeps them so.
- Parts named without any word about changing them are a copy, however many they are and
  whatever an earlier message, note or memory says about them.
- `copy_section` needs the headings as the draft writes them, so read it first with
  `unfold_workspace_item`. A part with no heading of its own is a `write` with scope
  `section_only` whose `plan_md` says to keep the text word for word.
- `answer` never replaces work: when the user asked for a change, make the change.
  Read the draft with `unfold_workspace_item` before you explain it.
- `handback` is not a refusal. The router answers the message in the same turn, so
  say nothing to the user. When this turn's context says you cannot hand back, act
  on the message or answer it.

# The user's words

The editor, the summarizer and the writer receive the user's message and answers
word for word. Never reword a request. What you add is what they cannot know: which
part of the document it touches, and what must stay unchanged. For an `edit`, say in
`keep_unchanged` which passage changes and that everything else stays: moving a
paragraph is not deleting it, and shortening one section leaves the others whole.

# Questions — `ask_writer_questions`

Ask only when a wrong guess would change or remove content.

- **Before a summary, a rewrite or an expansion**: up to 3 questions whose choices
  come from the document itself, so read it first with `unfold_workspace_item`. For
  example: what must stay in full, which section matters most, how long. Skip every
  point this message or an answer to THIS request already settles; when nothing is left to
  ask, do not ask.
- **Before a new document**: only when an unanswered question is pivotal to it. Look
  in `<unanswered_questions>` first; if the search already asked it, put it again with
  `reuse`. Missing names, numbers and dates are never questions: they are blanks in
  the plan.
- **Before a small edit**: only when the target or the change itself is unclear.
- A size the user gave («50%»، «النصف»، «800 كلمة») is settled. Never ask about size
  then.
- One round for each request. When `<pending_request>` is shown, its round is spent:
  act on the answers, and take the safest reading for whatever is still open.
- Up to 3 choices each, short, concrete, different from one another. The sheet adds a
  box for the user's own words, so never add «أخرى».

# The user's answers

`<answered_questions>` holds every question the user has answered, in full. An answer
often says more than was asked: facts, deadlines, what to stress, wording to avoid.
Use every part. A later statement wins over an earlier one. If two parts truly
conflict and it changes the document, ask. Never ask again what an answer settles.
Length, tone and what-to-keep choices belong to the request they were asked for: a new
request starts without them, also when <conversation_memory> or <your_notes> repeats
them as if they were standing. Only a rule the user stated for every document («كل
المذكرات لا تتجاوز صفحتين») stands. Never put such a choice in `keep_unchanged`,
`change_label` or `notes_md` for a request that did not ask for it.

An `edit` or a `summarize` keeps the draft's own numbers, dates and names, even when the
user gave another value later, in the chat or for another draft: changing one place would
make the draft contradict itself. This holds even when the notes or the memory call the
draft's value a mistake, or the user accepted the new one for another draft. So
`keep_unchanged` says "the numbers as this draft has them" and never gives a corrected
value, unless THIS message asks for the correction. The editor points the difference out and offers to
update it. When the user accepts («نعم حدّثه»), it is an `edit` of the same draft: name in
`keep_unchanged` the old value, the new one, and that every place changes, with any number
that follows from it left for the user to confirm.

# A new document: one plan, then write

A brand-new document needs one approved plan: choose the template, call
`present_plan_for_approval`, and after the reply emit `write`. Two new documents
share one plan. A rewrite, an expansion, a section on its own, an edit and a summary
have NO plan. After «اكتب مباشرة» (the context says so) skip the plan as well.

When the run resumes after a plan, the reply is an approval, a correction (fold it in
and write), or a different request that is not about writing: then `handback`.
A partial answer is still an answer. Never present a second plan unless the reply
changes the template or the document type.
"""

_FIELDS = """\
# Tools and outputs

| Tool | Use |
|---|---|
| `unfold_workspace_item("WI-N")` | Read one item in full. Before questions with choices, before an explanation, and whenever a summary is too thin. |
| `present_plan_for_approval(plan_md)` | The plan of a brand-new document. Ends the turn. |
| `ask_writer_questions` | The questions above. Ends the turn. |
| `writer_decision` | Your final decision: one action and its fields. |

- In each job, `selected_wis` and `role_assignments` choose what the writer reads
  (template / source / reference). Items you do not select never reach it. For a
  rewrite or an expansion, the old draft and the research behind it are added for you.
- Attachments are called «مرفق رقم n» or by name in anything the user reads, never
  `WI-n`. A draft is called «المسودة n», never `WI-n`. Digits are 1, 2, 3, never ١، ٢، ٣.
- `notes_md`: keep short notes for the next turns when something should be remembered
  (what the user insisted on, what is still open). Null when nothing changed.
- Where the rules above mention `PlannerDecision`, `parties`, `selected_wis` or
  `chosen_template`, those are fields of a job.
"""


def lead_system_prompt(completion_search: bool = False) -> str:
    """The static prompt. Raises when a borrowed section is gone (tested)."""
    parts = [
        _ROLE.rstrip(),
        _section("# Output language — strict rule"),
        _section("# Workspace item handles — strict rule"),
        _section("# Templates — `<templates_catalog>`"),
        _section("# The plan — `plan_md`"),
    ]
    if completion_search:
        parts.append("# Named legal texts\n\n" + base.COMPLETE_SEARCH_PASSAGE.rstrip())
    return "\n\n".join([*parts, _FIELDS.rstrip(), NO_INTERNALS_RULE])


# ── the turn ────────────────────────────────────────────────────────────────


@dataclass
class LeadContext:
    """What this turn knows beyond ``WriterPlannerDeps``."""

    threads: list[DraftThread] = field(default_factory=list)
    open_item_id: str | None = None
    session: "WriterSession | None" = None
    #: The request whose questions were just answered, skipped or typed under.
    pending: "PendingRequest | None" = None
    #: ``sheet`` (answered there) | ``write_now`` | ``typed``
    pending_how: str = ""
    answered: "list[AnsweredQuestion]" = field(default_factory=list)
    unanswered: list[dict] = field(default_factory=list)
    can_handback: bool = False
    #: A plan was approved, or the user chose «اكتب مباشرة».
    plan_settled: bool = False
    #: The request answered before the plan now being replied to.
    round_id: str | None = None
    #: The rendered <open_points> block, or None (agents/utils/shared_context.py).
    open_points_md: str | None = None
    #: The model was reminded once that another draft is open (agent.check_open_draft).
    open_reminded: bool = False

    @property
    def questions_spent(self) -> bool:
        return self.pending is not None

    @property
    def current_request(self) -> str | None:
        """The request whose answers are about the document written now."""
        return self.pending.request_id if self.pending is not None else self.round_id


def _draft_line(draft: Draft, thread: DraftThread, ctx: LeadContext, summary: str) -> list[str]:
    from backend.app.services.masking_service import encode_active

    latest = draft is thread.latest
    parts = [f"  - {draft.alias}", f"المسودة {draft.no}" + (" (latest)" if latest else "")]
    if draft.change_label:
        parts.append(f"change={encode_active(draft.change_label)}")
    source = find_draft(ctx.threads, draft.based_on_item_id)
    if source is not None:
        parts.append(
            f"built on المسودة {source.no}" if source.thread_id == draft.thread_id
            else f"built on another document: {source.alias}"
        )
    parts.append(f"words={draft.word_count}")
    parts.append(f"at={draft.created_at[:16].replace('T', ' ')}")
    if draft.item_id == ctx.open_item_id:
        parts.append("**open on the user's screen**")
    if ctx.session is not None and draft.item_id == ctx.session.last_item_id:
        parts.append("**last worked on**")
    lines = [" | ".join(parts)]
    if latest and summary:
        lines.append(f"    summary: {summary}")
    return lines


def _render_drafts(deps: "WriterPlannerDeps", ctx: LeadContext) -> str:
    from backend.app.services.masking_service import encode_active

    if not ctx.threads:
        return "(no written documents yet)"
    summaries = {str(v.item_id): v.summary for v in deps.prior_artifacts}
    lines: list[str] = []
    for thread in ctx.threads:
        lines.append(f"- «{encode_active(thread.latest.title)}» | type={thread.latest.subtype or '?'}")
        for draft in reversed(thread.drafts):
            summary = base._truncate(encode_active(summaries.get(draft.item_id, "")), max_chars=500)
            lines += _draft_line(draft, thread, ctx, summary)
    return "\n".join(lines)


def _render_unanswered(rows: list[dict]) -> str:
    from backend.app.services.masking_service import encode_active

    lines = []
    for n, q in enumerate(rows, start=1):
        who = "you" if q.get("asked_by") == "writer" else "the search"
        labels = [str(o.get("label") or "") for o in q.get("options") or [] if isinstance(o, dict)]
        lines.append(f"  - Q-{n} | asked by {who} | {encode_active(str(q.get('text') or ''))}")
        if labels:
            lines.append(f"    choices: {encode_active(' | '.join(labels))}")
        if q.get("why_open"):
            lines.append(f"    why: {encode_active(str(q['why_open']))}")
    return "\n".join(lines)


_PENDING_HOW = {
    "sheet": (
        "The user has just answered your questions about this request (see <answered_questions>). Carry the "
        "request out now. Anything left unanswered: take the safest reading, do not ask again."
    ),
    "write_now": (
        "The user chose «اكتب مباشرة»: carry the request out now, with the answers there are and without a plan. "
        "Take the safest reading and remove nothing they did not ask to remove."
    ),
    "typed": (
        "Your questions about this request are still open and the user typed the message above. If it answers "
        "them or says to go on, carry the request out; the message is then kept as the answer. If it is a "
        "different request, act on that instead."
    ),
}


def _render_pending(ctx: LeadContext) -> list[str]:
    from backend.app.services.masking_service import encode_active

    if ctx.pending is None:
        return []
    target = find_draft(ctx.threads, ctx.pending.target_item_id)
    lines = ["<pending_request>", _PENDING_HOW[ctx.pending_how], "The request, in the user's own words:"]
    lines += [encode_active(w) for w in ctx.pending.words]
    lines.append(f"The questions were asked before: {ctx.pending.before}")
    if target is not None:
        lines.append(f"About: {target.alias} (المسودة {target.no})")
    return [*lines, "</pending_request>", ""]


def build_lead_instructions(deps: "WriterPlannerDeps", ctx: LeadContext) -> str:
    """The per-turn block. A pure read, called once before the run (to mint and
    store the masked values) and again inside it."""
    from backend.app.services.masking_service import encode_active

    from .answers import finished_choices, render_answered

    draft_ids = {d.item_id for t in ctx.threads for d in t.drafts}
    attached_ids = {str(getattr(it, "item_id", "") or "") for it in deps.attached_items}
    attached = base._render_attached_items(deps.attached_items)
    prior = base._render_prior_artifacts([
        v for v in deps.prior_artifacts
        if str(v.item_id) not in attached_ids and not (v.kind == KIND and str(v.item_id) in draft_ids)
    ])
    msgs = base._render_recent_messages(deps.recent_messages)
    compaction = base._render_compaction_summary(deps.compaction_summary_md)

    parts: list[str] = [today_line(), "", "# Current user turn", "", "<intent>", deps.intent or "(empty)", "</intent>", ""]
    parts += _render_pending(ctx)
    answered = render_answered(ctx.answered, planner=True, current=ctx.current_request)
    if answered:
        parts += [answered, ""]
    if deps.conversation_memory_md:
        parts += [deps.conversation_memory_md, base._MEMORY_PLAN_NOTE, ""]
    if compaction:
        parts += ["<conversation_summary>", compaction, "</conversation_summary>", ""]
    if msgs:
        parts += ["<recent_messages>", msgs, "</recent_messages>", ""]
    if ctx.session is not None and ctx.session.notes_md.strip():
        parts += ["<your_notes>", encode_active(ctx.session.notes_md.strip()), "</your_notes>", ""]
    parts += ["# Written documents", "", "<drafts>", _render_drafts(deps, ctx), "</drafts>", ""]
    if ctx.unanswered:
        parts += ["<unanswered_questions>", _render_unanswered(ctx.unanswered), "</unanswered_questions>", ""]
    if ctx.open_points_md:
        parts += ["# What the searches settled and what is still open", "", WRITER_POINTS_NOTE.rstrip(), "", ctx.open_points_md, ""]
    parts += ["# Other items", ""]
    if base._has_family_line(attached, prior):
        parts += [base._MERGE_FAMILY_NOTE, ""]
    parts += ["<attached_items>", attached, "</attached_items>", "", "<prior_artifacts>", prior, "</prior_artifacts>", ""]
    open_draft = find_draft(ctx.threads, ctx.open_item_id)
    if open_draft is not None:
        parts += [
            f"Open on the user's screen now: {open_draft.alias} (المسودة {open_draft.no}). A request that names no "
            "draft is about this one, whatever the chat last opened or discussed.", "",
        ]
    parts += [
        "# Templates — the user's own (خاص) + ours (عام), titles only", "",
        "<templates_catalog>", base._render_templates_catalog(deps.user_templates), "</templates_catalog>", "",
        f"# Writing preferences\n\ndetail_level: {deps.style.detail_level} | tone: {deps.style.tone}", "",
        f"# This turn\n\nCan hand back: {'yes' if ctx.can_handback else 'NO'}"
        f" | Plan settled: {'yes' if ctx.plan_settled else 'no'}"
        f" | Questions already asked for this request: {'yes' if ctx.questions_spent else 'no'}",
    ]
    finished = finished_choices(ctx.answered, ctx.current_request)
    if finished:
        # Last, so it is read after the chat, the memory and the notes that repeat them.
        parts += [
            "", "# Finished choices", "",
            "The user said this for EARLIER writing requests, which are done:", finished,
            "The tone, style, length, structure and what-to-keep in it are over, also where the chat, the memory or "
            "your notes repeat them. This request names its own, or has none. When it has none, first ask where a "
            "question is due; if the user wants no questions, the tone is that of the draft in based_on, and "
            "plan_md says so («النبرة: نبرة المسودة المبنية عليها كما هي»). Facts of the case above still hold.",
        ]
    return "\n".join(parts)


__all__ = ["LeadContext", "build_lead_instructions", "lead_system_prompt"]
