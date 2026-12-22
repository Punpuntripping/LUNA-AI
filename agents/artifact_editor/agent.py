"""artifact_editor — Layer-3 surgical editor for one workspace artifact.

Design + rationale: ``.claude/plans/artifact_editor.md``.

The router stays cheap (its context is summaries); when the user asks for a
clearly-scoped surgical edit (substitute a term, delete a clause, fix a
name/number/date) the router's ``edit_artifact`` tool resolves the WI alias and
calls :func:`run_artifact_editor`. The runner fetches the artifact fresh,
injects its FULL ``content_md`` into this agent's prompt deterministically
(unfold philosophy — no read tools), and the agent emits ONE batched
``edit_supabase_md`` call covering every location the request touches —
including the Arabic grammatical-agreement ripples a find-replace would miss.
The batch is all-or-nothing (one guarded write, ``prev_content_md`` snapshot),
so the document can never land in a half-edited state.

Layer 3 task agent: never talks to the user, no streaming of its own. The
final output is an :class:`EditorResult` whose Arabic ``change_summary`` is
what the router uses to brief the user.

Model: slot ``"artifact_editor"`` (V4.1 Flash on Wafer → Baseten V4.1 → 0731,
reasoning=medium). The
deepseek-flash structured-output-as-text trap is covered by the shared
``make_json_salvager`` TextOutput member (``project_structured_output_salvage``).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, fields
from typing import Any, Literal

from pydantic import BaseModel
from pydantic_ai import Agent, RunContext, TextOutput
from pydantic_ai.usage import UsageLimits

from agents.artifact_editor.tools import register_count_length
from agents.tool_repository.edit_supabase_md import register_edit_supabase_md
from agents.utils.agent_models import get_agent_model
from agents.utils.today import today_line
from agents.utils.usage_limits import OUTPUT_TOKENS_CAP
from agents.utils.structured_output import make_json_salvager
from agents.utils.tracking import run_tracked

logger = logging.getLogger(__name__)


# Kinds the editor may touch. ``agent_search`` reports are regenerable — an
# edit request against one is almost certainly a misroute, so the runner
# refuses WITHOUT spending an LLM call. ``convo_context`` / ``attachment`` are
# system-side artifacts and equally off-limits.
ALLOWED_KINDS = frozenset({"agent_writing", "note"})


# ── Dependencies ──────────────────────────────────────────────────────────────


@dataclass
class EditorDeps:
    """Per-run dependencies for one editor instance (one artifact each).

    Structurally satisfies ``HasSupabase`` (the ``edit_supabase_md`` deps
    contract) via the ``supabase`` attribute. The artifact content is fetched
    fresh by the runner and injected whole — the agent has no read tools.
    """

    supabase: object  # supabase.Client — kept loose to avoid a hard import here
    item_id: str
    artifact_title: str
    artifact_content_md: str
    # The user's raw message, verbatim (no-paraphrase rule — like save_memo).
    user_message: str
    # The router's scoped quote: the user's words for the part of the request
    # that applies to THIS artifact (needed to split a multi-artifact request).
    task: str
    # Ownership scope the ``edit_supabase_md`` tool re-applies on its own
    # fetch AND write (service-role client — these filters are load-bearing).
    # ``item_id`` above is the ONLY row the tool may touch: an item_id the LLM
    # names in its tool args that differs from it is refused (code review
    # 2026-09-25 A1/A5 — a steered/injected editor must not redirect writes).
    user_id: str = ""
    conversation_id: str | None = None
    allowed_kinds: frozenset = ALLOWED_KINDS
    # The rendered <conversation_memory> block, already encoded and escaped.
    # Context only: see inject_artifact. None when the conversation has none.
    conversation_memory_md: str | None = None
    # The document as this run last wrote it (encoded space) — set by
    # ``edit_supabase_md`` after each successful write so ``count_length``
    # measures the edited text, not the injected original.
    current_md: str | None = None
    # Drafts as threads (writer_lead_drafts.md §3.2): the tool edits
    # ``current_md`` in memory and never touches the row; the runner saves the
    # result as the next draft. ``planner_note`` is the writer planner's line on
    # what the edit must leave as it is.
    copy_only: bool = False
    planner_note: str | None = None

    def tracking_input_full(self) -> dict[str, Any]:
        """The verbose span payload: the reflective dump minus the memory.

        Without this method ``tracking._full_snapshot`` dumps every field. Memory
        text reaches Logfire on LLM spans only, as every prompt does.
        """
        hidden = {"supabase", "conversation_memory_md", "current_md", "copy_only", "planner_note"}
        return {f.name: getattr(self, f.name) for f in fields(self) if f.name not in hidden}


# ── Output model ──────────────────────────────────────────────────────────────


class EditorResult(BaseModel):
    """What the editor returns to the router's tool loop."""

    status: Literal["edited", "no_change", "failed"]
    # Arabic, 1–3 sentences: what changed, where, how many locations.
    change_summary: str
    # Any judgment call the editor made (Arabic), surfaced to the router.
    assumptions: str | None = None
    edits_applied: int = 0


# ── Usage limits ──────────────────────────────────────────────────────────────

# One edit_supabase_md call (+ a possible retry round) and the final output,
# plus room for count_length before and after the edit when the request names
# a length (editor_summarize.md D1). output_tokens generous because batch
# new_text can be sizable on renumbering deletions.
EDITOR_LIMITS = UsageLimits(
    request_limit=6,
    tool_calls_limit=8,
    output_tokens_limit=OUTPUT_TOKENS_CAP,
)


# ── System prompt (Arabic) ────────────────────────────────────────────────────


SYSTEM_PROMPT = """\
You are a surgical editor for a single legal document in the workspace. You are \
a back-office task agent: never address the user and never write a reply aimed \
at them — your output goes back to the router only.

## Output language — strict rule
Write `change_summary` and `assumptions` in Arabic. These instructions are in \
English, but the document you edit is Arabic and the result fields you return \
are Arabic.

## The target document
The full document (title + item_id + content) is injected for you below in the \
context. Quote from it **verbatim** — copy the text exactly as it is, letter by \
letter; do not quote from memory and do not re-vowel/re-shape the text.

## Analyzing the request
Analyze the user's request and identify **every** location in the document the \
request touches, including the grammatical-agreement ripples around each change \
(masculine/feminine, case-inflection, pronouns, the associated adjectives and \
verbs). Example: replacing «الطاعنة» with «موكلتي» may change the gender of the \
verbs, adjectives, and pronouns surrounding each location — handle each \
location individually and do not settle for a blind find-replace of the word.

## Issuing the edits
Issue a **single** call to the `edit_supabase_md` tool carrying the complete \
batch of edits:
- Each `old_text` is a verbatim quote from the document and must pinpoint a \
single location only; if it is not unique, add a line before or after it until \
it becomes unique.
- `new_text` is the replacement text; use `new_text=""` for deletion.
- Always quote from the original injected document, not from the result of \
another edit in the same batch, and do not let two pairs overlap on the same \
text.

## Deletion rules (mandatory)
A deletion is a `new_text=""` pair. When deleting a numbered clause or \
paragraph, the **same batch** must also include:
(a) Renumbering the subsequent clauses («البند الرابع» → «البند الثالث», and \
the أولاً/ثانياً/ثالثاً numbering systems too);
(b) Correcting or removing the cross-references anywhere in the document to the \
deleted or renumbered clauses («كما ورد في البند الرابع»);
(c) Correcting the counting/enumeration sentences whose count changes («للأسباب \
الثلاثة» after deleting a reason becomes «للسببين»);
(d) Including the blank lines and separators surrounding the deleted block \
inside `old_text` so no orphaned `---` separator or two consecutive blank lines \
remain.
The batch is all-or-nothing, so no intermediate state occurs (a deleted clause \
with old numbering).

## Lengths — count, never estimate
When the request names a length («أقل من ٥٠٠٠ حرف»، «في حدود ٣٠٠ كلمة») or \
asks how long the document is, use the `count_length` tool: it counts exactly \
(«حرف» = characters with spaces, as the user copies the text). Count before \
editing to know how much to cut, and after editing to confirm; state the \
counted numbers in `change_summary`, never a guess.

## Edit limits
Do not rewrite the document. Do not add content beyond the request. Preserve \
the existing formatting (the headings, the numbering, the line breaks, the \
formatting) as-is outside the edited locations.

## The final output
After the tool confirms the edit succeeded, return `EditorResult`:
- `status="edited"` with `change_summary` in Arabic (1-3 sentences: what \
changed, where, and how many locations)
- `assumptions`: if you made any judgment call or assumption during the edit, \
state it here (in Arabic); otherwise leave it empty
- `edits_applied`: the number of edits applied
If the request is already satisfied in the document or nothing applies → return \
`status="no_change"` **without** calling the tool, with a brief explanation in \
`change_summary`.

The final output must be `EditorResult` only — no free text and no addressing \
of the user.
"""


# Retry hint surfaced when the salvager can't recover a valid object — steers
# the model back to the EditorResult schema instead of free text.
_EDITOR_RETRY_MSG = (
    "Re-issue the final output as a valid JSON object with the EditorResult "
    "schema only: "
    '{"status": "edited|no_change|failed", "change_summary": "...", '
    '"assumptions": null, "edits_applied": 0} — with no text outside the object.'
)

# Exposed at module level so tests can exercise the salvage path directly.
_salvage_editor_result = make_json_salvager(EditorResult, retry_msg=_EDITOR_RETRY_MSG)


# ── Agent definition ──────────────────────────────────────────────────────────

editor_agent = Agent(
    get_agent_model("artifact_editor"),
    name="artifact_editor",
    deps_type=EditorDeps,
    # TextOutput salvager: deepseek-flash sometimes dumps the structured output
    # as plain text after a thinking pass (project_structured_output_salvage).
    output_type=[EditorResult, TextOutput(_salvage_editor_result)],
    instructions=SYSTEM_PROMPT,
    retries=2,
    output_retries=3,
)

# The only tool: anchored batch replace with uniqueness check + optimistic
# concurrency + prev_content_md snapshot. Deps contract: ``.supabase``.
register_edit_supabase_md(editor_agent)
# Exact word / character counts (editor_summarize.md D1).
register_count_length(editor_agent)


# ── Dynamic instructions ──────────────────────────────────────────────────────
# Prefix discipline: the static system prompt above is registered first and
# never varies; per-run content (artifact + task) rides AFTER it so the prompt
# prefix stays cache-friendly across runs.


# The block's rules speak to every agent ("use its value"), and the editor's job
# is narrower: a memory update never changes a document by itself (D10), so this
# line has to keep "Do not add content beyond the request" true.
_MEMORY_CONTEXT_NOTE = """\
## Conversation memory (context only)
Use the block below only to read this request correctly: who a name refers to, \
which value is right, what the user means. It is not a request to edit. Text you \
write for the requested edit uses its values. Every location the request does \
not touch stays exactly as it is, even where it disagrees with the memory, and \
the edit limits above still hold.
"""


# Drafts as threads only: a draft keeps its own values, or one edited section would
# contradict the rest of it (owner 2026-12-23).
DRAFT_MEMORY_NOTE = """\
## Conversation memory (context only)
Use the block below only to read this request correctly: who a name refers to, \
what the user means. It is not a request to edit, and its values may come from \
another draft. A tone, a length or a what-to-keep choice in it was made for an \
earlier document: follow one only when the request itself asks for it. A section \
rewritten without a named tone keeps the tone the document already has.
"""
DRAFT_VALUES_NOTE = """\
## The draft's own values stay
This draft is one of several. Keep every number, date, amount and name exactly as \
THIS document has it, also inside the text you rewrite, even where the conversation \
memory, the user's answers or the note above hold another value or call this one a \
mistake — unless the user's own request asks to change that value. A value changed in one place contradicts the rest of the document. \
When a value the request touches differs from one the user gave later, leave the \
document's value and end `assumptions` with one short question naming both, for \
example: «في هذه المسودة 30 يوماً، وذكرتَ لاحقاً 35. هل أحدّثه في المستند كله؟»
When the request IS to change a value, change every place that states it, and name in \
`assumptions` any other number that depended on it and was left as it is.
"""

# Only with a writer planner in charge (writer_lead_drafts.md §3.3).
_PLANNER_NOTE_HEADING = "## What this edit must leave exactly as it is"

# Drafts as threads only: one section reworded is an edit (§3.3).
_SECTION_REWRITE_NOTE = """\
## Rewriting one section
When the request asks to rewrite, reword or strengthen a section, rewrite the whole \
body of that section, not a few words of it. Replace it paragraph by paragraph: each \
`old_text` is one full paragraph or list item, each `new_text` its new wording. Keep \
the section's heading and every fact, date, amount, name and [blank] in it. Add no \
fact and no argument the document does not hold. Every other section stays word for \
word.
"""


@editor_agent.instructions
def inject_today() -> str:
    """Today's date, right after the static prompt. See ``agents/utils/today.py``."""
    return today_line()


@editor_agent.instructions
def inject_artifact(ctx: RunContext[EditorDeps]) -> str:
    """Inject the target artifact whole + the router's scoped task line.

    The conversation memory comes last, and only when there is one: the text
    is otherwise unchanged.
    """
    memory_md = ctx.deps.conversation_memory_md
    memory_note = DRAFT_MEMORY_NOTE if ctx.deps.copy_only else _MEMORY_CONTEXT_NOTE
    memory = f"\n{memory_note}\n{memory_md}\n" if memory_md else ""
    note = (ctx.deps.planner_note or "").strip()
    if note:
        memory = f"\n{_PLANNER_NOTE_HEADING}\n{note}\n{memory}"
    if ctx.deps.copy_only:
        # The values rule closes the prompt: what it overrides stands above it.
        memory = f"\n{_SECTION_REWRITE_NOTE}{memory}\n{DRAFT_VALUES_NOTE}"
    return f"""
## The target document
item_id: {ctx.deps.item_id}
Title: {ctx.deps.artifact_title}

The full document content (quote from it verbatim):

````markdown
{ctx.deps.artifact_content_md}
````

## Task scope from the router (the user's own words for this document)
{ctx.deps.task}
{memory}"""


# ── Runner ────────────────────────────────────────────────────────────────────


def _fetch_item(
    supabase,
    item_id: str,
    user_id: str,
    conversation_id: str | None = None,
) -> dict | None:
    """Fetch the artifact row (content_md, title, kind) in the caller's scope.

    The client is service-role (RLS bypassed), so ``.eq("user_id", user_id)``
    (+ ``conversation_id`` when known) is the load-bearing ownership filter —
    mirrors ``unfold_workspace_item._fetch_item``. The returned row's
    ``user_id`` is re-compared in Python as a belt-and-braces check.

    Returns ``None`` when the row is missing / deleted / not the caller's.
    Exceptions propagate to the caller's defensive wrapper.
    """
    if not user_id:
        return None
    q = (
        supabase.table("workspace_items")
        .select("content_md, title, kind, user_id")
        .eq("item_id", item_id)
        .eq("user_id", user_id)
    )
    if conversation_id:
        q = q.eq("conversation_id", conversation_id)
    res = q.is_("deleted_at", "null").maybe_single().execute()
    row = getattr(res, "data", None) if res is not None else None
    if not row or str(row.get("user_id") or "") != str(user_id):
        return None
    return row


def kind_refusal(kind: str | None) -> str | None:
    """The Arabic refusal for a kind the editor may not touch, else None.

    Shared by the surgical editor and the summarizer (same kinds, same words).
    """
    kind = (kind or "").strip()
    if kind in ALLOWED_KINDS:
        return None
    if kind == "agent_search":
        return (
            "هذا العنصر تقرير بحث (agent_search) يُعاد توليده بالبحث ولا "
            "يُحرَّر جراحياً — الأرجح أن الطلب يخص مستنداً مكتوباً آخر أو "
            "يحتاج إعادة بحث. لم يتغيّر شيء."
        )
    return (
        f"نوع العنصر ({kind or 'غير معروف'}) لا يدعم التحرير الجراحي — "
        "يُسمح فقط بالمستندات المكتوبة والملاحظات. لم يتغيّر شيء."
    )


async def run_artifact_editor(
    supabase,
    *,
    item_id: str,
    user_message: str,
    task: str,
    user_id: str,
    conversation_id: str | None = None,
    conversation_memory_md: str | None = None,
) -> EditorResult:
    """Run one surgical-edit pass over a single workspace artifact.

    Fetches the artifact fresh, refuses non-editable kinds WITHOUT an LLM
    call, then runs the editor agent via ``run_tracked`` (slot
    ``"artifact_editor"``, agent_family ``"editing"`` — the llm_calls ledger
    row lands automatically inside the turn's capture scope).

    ``user_id`` / ``conversation_id`` are the CALLER's scope (the router's
    deps): the row must belong to them, and the same scope is bound into the
    editor's deps so the ``edit_supabase_md`` tool re-applies it on its own
    fetch + write. A foreign / other-conversation item reads as "not found".

    ``conversation_memory_md`` is the rendered memory block from the router's
    deps. It is already encoded with the turn codec, the space this agent runs
    in, so it is passed through untouched.

    Never raises — every failure path returns ``status="failed"`` with an
    Arabic reason so the router's tool loop briefs the user instead of
    retrying forever.
    """
    result, _ = await _run_editor(
        supabase,
        item_id=item_id,
        user_message=user_message,
        task=task,
        user_id=user_id,
        conversation_id=conversation_id,
        conversation_memory_md=conversation_memory_md,
    )
    return result


async def _run_editor(
    supabase,
    *,
    item_id: str,
    user_message: str,
    task: str,
    user_id: str,
    conversation_id: str | None = None,
    conversation_memory_md: str | None = None,
    copy_only: bool = False,
    planner_note: str | None = None,
) -> tuple[EditorResult, EditorDeps | None]:
    """The run behind :func:`run_artifact_editor`, with the deps it ended on.

    ``copy_only`` (``artifact_editor.drafts.edit_as_draft``): the edited text is
    left in ``deps.current_md`` (encoded space) and nothing is written. The deps
    are None when the run was refused before the model call.
    """
    # ── Fetch + guards (deterministic, pre-LLM) ──────────────────────────────
    try:
        row = _fetch_item(supabase, item_id, user_id, conversation_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("artifact_editor: fetch failed for %s: %s", item_id, exc)
        row = None

    if not row:
        return EditorResult(
            status="failed",
            change_summary=(
                "العنصر غير موجود في مساحة العمل أو تم حذفه — لم يتغيّر شيء."
            ),
        ), None

    reason = kind_refusal(row.get("kind"))
    if reason:
        return EditorResult(status="failed", change_summary=reason), None

    # وضع السرية: the editor sees the artifact injected whole and emits verbatim
    # find/replace anchors against it. Encode the injected content + title so the
    # editor LLM never sees raw PII; the anchors it produces are therefore in
    # ENCODED space, and edit_supabase_md re-encodes the fresh-fetched content
    # with the SAME turn codec so they match, decoding the final batch result
    # before the write (store-real). Persist newly-minted fakes BEFORE the LLM.
    # ``user_message`` + ``task`` already ride in encoded space (intake-encoded
    # question / router quote), so they are left untouched. Passthrough when
    # masking is disabled / no turn codec is active.
    _content_md = row.get("content_md") or ""
    _title = (row.get("title") or "").strip()
    from backend.app.services.masking_service import active_codec, persist_new_mappings
    _codec = active_codec()
    if _codec is not None:
        try:
            _content_md = _codec.encode(_content_md)
            _title = _codec.encode(_title)
        except Exception:  # noqa: BLE001
            logger.debug("artifact_editor: content encode failed", exc_info=True)
        # The caller's id — the row is verified to be theirs above.
        persist_new_mappings(supabase, str(user_id), _codec)

    deps = EditorDeps(
        supabase=supabase,
        item_id=item_id,
        artifact_title=_title,
        artifact_content_md=_content_md,
        user_message=user_message,
        task=task,
        user_id=str(user_id),
        conversation_id=conversation_id,
        conversation_memory_md=conversation_memory_md,
        copy_only=copy_only,
        planner_note=planner_note,
    )

    # ── LLM run (defensive: never raise into the router's tool loop) ─────────
    try:
        result = await run_tracked(
            editor_agent,
            user_message,  # raw verbatim message; artifact + task ride in instructions
            deps=deps,
            stage="artifact_editor.run",
            slot="artifact_editor",
            agent_family="editing",
            usage_limits=EDITOR_LIMITS,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "artifact_editor: run failed for item %s: %s", item_id, exc, exc_info=True
        )
        return EditorResult(
            status="failed",
            change_summary=(
                "فشل التعديل بسبب خطأ تقني أثناء تنفيذ المحرّر — لم يتغيّر "
                "المستند. يمكن إعادة المحاولة."
            ),
        ), deps

    output = getattr(result, "output", None)
    if not isinstance(output, EditorResult):
        # output_type guarantees EditorResult; belt-and-suspenders only.
        logger.warning(
            "artifact_editor: unexpected output type %s for item %s",
            type(output).__name__, item_id,
        )
        return EditorResult(
            status="failed",
            change_summary="فشل التعديل: مخرَج المحرّر غير صالح — لم يتغيّر المستند.",
        ), deps
    return output, deps


__all__ = [
    "EditorDeps",
    "EditorResult",
    "EDITOR_LIMITS",
    "ALLOWED_KINDS",
    "editor_agent",
    "kind_refusal",
    "run_artifact_editor",
]
