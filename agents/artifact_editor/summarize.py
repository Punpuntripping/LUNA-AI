"""summarize — the artifact editor's summary mode (editor_summarize.md).

The router's ``summarize_artifact`` tool sends «لخصها» / «اختصرها» / «اختصرها
إلى ٥٠٠٠ حرف» on one of our written items here. The agent writes a shorter
version of the document into an in-memory draft, measures it with the exact
counting tool, adjusts until it meets the length, and the runner saves the
draft as a NEW workspace item: the original is never written (owner D3).

Same model slot as the surgical editor (``artifact_editor``), own static
prompt: the editor's prompt forbids rewriting, this one is about condensing.

Layer 3 task agent: never talks to the user. The router briefs the user from
the returned ``change_summary`` plus a before → after length line computed in
code (never the model's numbers).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, fields
from typing import Any

from pydantic_ai import Agent, ModelRetry, RunContext, TextOutput
from pydantic_ai.usage import UsageLimits

from agents.artifact_editor.agent import (
    ALLOWED_KINDS,
    EditorResult,
    _MEMORY_CONTEXT_NOTE,
    DRAFT_MEMORY_NOTE,
    DRAFT_VALUES_NOTE,
    _salvage_editor_result,
    kind_refusal,
)
from agents.artifact_editor.length import (
    AIM_PLAN,
    Length,
    describe_ar,
    length_report,
    measure,
    parse_percent,
    parse_target,
)
from agents.artifact_editor.tools import register_count_length
from agents.tool_repository.edit_supabase_md import EditPair, MatchError, apply_edits
from agents.utils.agent_models import get_agent_model
from agents.utils.today import today_line
from agents.utils.tracking import run_tracked
from agents.utils.usage_limits import OUTPUT_TOKENS_CAP

logger = logging.getLogger(__name__)

TITLE_SUFFIX = "نسخة مختصرة"


# ── Dependencies ──────────────────────────────────────────────────────────────


@dataclass
class SummarizerDeps:
    """One summary run over one artifact. The source is read-only here: the
    tools only change ``draft_md``; the runner inserts the copy afterwards."""

    supabase: object
    item_id: str
    artifact_title: str
    artifact_content_md: str
    user_message: str
    task: str
    user_id: str = ""
    conversation_id: str | None = None
    allowed_kinds: frozenset = ALLOWED_KINDS
    conversation_memory_md: str | None = None
    # The shortened document so far (encoded space). None until write_draft.
    draft_md: str | None = None
    # The length the request names, read once by code (``parse_target``).
    target_chars: int | None = None
    target_words: int | None = None
    # The share of the original the user chose («50% من حجمها»), when the
    # character target came from it: a summary with no NAMED count → the
    # formal parts stay (owner D5).
    target_percent: int | None = None
    # Drafts as threads (writer_lead_drafts.md §3.2): what the user answered
    # before the summary — points to keep, points to reduce.
    answers_md: str | None = None
    # The copy is a draft: it keeps the values of the draft it shortens.
    as_draft: bool = False

    def tracking_input_full(self) -> dict[str, Any]:
        hidden = {"supabase", "conversation_memory_md", "draft_md", "answers_md", "as_draft"}
        return {f.name: getattr(self, f.name) for f in fields(self) if f.name not in hidden}


# One write_draft, one or two fixes, a count, the final output — with room to
# spare: a trial run (2026-12-16) reached the band on its 8th request and was
# cut off before its final output at a limit of 8.
SUMMARY_LIMITS = UsageLimits(
    request_limit=14,
    tool_calls_limit=16,
    output_tokens_limit=OUTPUT_TOKENS_CAP,
)


# ── System prompt ─────────────────────────────────────────────────────────────


SYSTEM_PROMPT = """\
You shorten a single legal document from the workspace into a NEW, shorter \
copy. The original stays as it is; your draft becomes a separate document. You \
are a back-office task agent: never address the user — your output goes back \
to the router only.

## Output language — strict rule
The draft is Arabic, like the document. Write `change_summary` and \
`assumptions` in Arabic, with numbers in Latin digits (4968, not ٤٩٦٨).

## Two kinds of request — read the user's words
**A. A summary with no character or word count** («لخصها»، «اختصرها»، \
«قصّرها»، or a share of the document such as «50% من حجمها»): keep the formal \
parts — the title line, the opening/الديباجة, بيانات القضية, the introduction, \
الطلبات and المرفقات — tightened but present. Condense the facts and the \
arguments to their core. The share arrives below as a number of characters \
fixed by code: hold to it like any length (90–100%).

**B. A summary WITH a length** («اختصرها إلى ٥٠٠٠ حرف»، «في حدود ٨٠٠ كلمة»): \
remove the formal parts entirely — the title line, the opening/الديباجة \
(البسملة، «فضيلة الشيخ…»، السلام), بيانات القضية, the introduction \
(«بالإشارة إلى…»), الطلبات, المرفقات, and any closing salutation or signature. \
Spend the whole budget on the facts and the arguments.
- «حرف» = characters counted by the tools (spaces included); «كلمة» = words. \
Arabic-Indic digits are numbers too («٥٠٠٠» = 5000). A length in pages: count \
300 words a page and say so in `assumptions`.
- Land between 90% and 100% of the number — never over it, and not far under \
it: a draft much shorter than asked throws away substance the user wanted.
- If the original is already within the number, change nothing: return \
`status="no_change"` with its counted length.

## What is NOT a formal part
«الدفوع الشكلية» — non-acceptance for prematurity (سابقة الأوان), lack of \
jurisdiction, lack of standing, limitation — are ARGUMENTS, often the main \
defence. Never drop them as "formal". The same for «الوقائع»: facts are \
substance; shorten them, keep what the arguments rest on.

## Fidelity
- Add nothing: no new fact, article, ruling, argument or request.
- Keep names, numbers, dates, amounts, case numbers and article numbers exactly \
as written (copy them). Keep each cited article/ruling with the point it \
supports; keep «مرفق رقم n» references and citation markers next to the \
sentences that keep them.
- Every argument of the original stays, condensed to its core reasoning. Only \
when a length cannot hold them all, drop the weakest or repeated ones and name \
them in `assumptions`.
- Keep the document's markdown shape: `##` headings for the sections you keep, \
numbered points where the original numbers them.

## How to work
1. The original and its counted length (total and per section) are injected \
below; when the request names a length, so is a budget per section. Plan the \
draft section by section against those numbers before writing — a draft \
written by feel comes out far longer than intended.
2. Call `write_draft` once with the WHOLE shortened document. When the user \
gave a length, pass it (`target_chars` or `target_words`) so the tool reports \
where the draft stands.
3. Read the counts the tool returns. Over the number, or under its 90% band → \
the tool gives a budget per section: follow it. Fix the draft with \
`edit_draft`, not by rewriting it: in ONE call, delete whole sentences and \
paragraphs from the sections over their budget (`old_text` quoted verbatim \
from the CURRENT draft and unique, `new_text=""`) until the deletions add up \
to the gap — a whole rewrite is slow and in practice cuts only a few percent. \
`write_draft` again only when the draft is more than 40% over. Under the \
band → restore a sentence from the original with `edit_draft`. Stop as soon \
as the draft is within the band. Never estimate a length yourself — \
`count_length` counts any passage or the whole draft.
4. Return `EditorResult`: `status="edited"`, `change_summary` in Arabic (1-3 \
sentences: what you kept, what you removed, and the counted length), \
`assumptions` for any judgment call, `edits_applied=0`.

The final output must be `EditorResult` only — no free text and no addressing \
of the user.
"""


summarizer_agent = Agent(
    get_agent_model("artifact_editor"),
    name="artifact_summarizer",
    deps_type=SummarizerDeps,
    output_type=[EditorResult, TextOutput(_salvage_editor_result)],
    instructions=SYSTEM_PROMPT,
    retries=2,
    output_retries=3,
)

register_count_length(summarizer_agent)


def _pinned(deps: SummarizerDeps, chars: int | None, words: int | None):
    """The target the code pinned wins over what the model passes."""
    if deps.target_chars or deps.target_words:
        return deps.target_chars, deps.target_words
    return chars, words


@summarizer_agent.tool
async def write_draft(  # noqa: RUF029 — in-memory, nothing to await
    ctx: RunContext[SummarizerDeps],
    content_md: str,
    target_chars: int | None = None,
    target_words: int | None = None,
) -> str:
    """Set the WHOLE shortened document (markdown). Replaces any earlier draft.

    Nothing is saved to the workspace until you finish; the original document
    is never changed.

    Args:
        content_md: The complete shortened document.
        target_chars: The user's character limit, if they gave one.
        target_words: The user's word limit, if they gave one.

    Returns:
        The draft's exact length (total + per section) and where it stands
        against the target.
    """
    text = (content_md or "").strip()
    if not text:
        raise ModelRetry("content_md is empty — pass the whole shortened document.")
    ctx.deps.draft_md = text
    target_chars, target_words = _pinned(ctx.deps, target_chars, target_words)
    report = length_report(
        text, label="the draft", target_chars=target_chars, target_words=target_words
    )
    return "Draft saved.\n" + report


@summarizer_agent.tool
async def edit_draft(  # noqa: RUF029 — in-memory, nothing to await
    ctx: RunContext[SummarizerDeps],
    edits: list[EditPair],
    target_chars: int | None = None,
    target_words: int | None = None,
) -> str:
    """Fix the current draft with anchored replacements (all-or-nothing).

    Quote each ``old_text`` verbatim from the CURRENT draft (not the original);
    it must identify exactly one place. ``new_text=""`` deletes.

    Returns:
        The new length against the target, then the full current draft so your
        next quotes match it.
    """
    if ctx.deps.draft_md is None:
        raise ModelRetry("There is no draft yet — call write_draft first.")
    pairs = [p for p in edits if p.old_text != p.new_text]
    if not pairs:
        return "No change: every old_text equals its new_text."
    try:
        new_draft, _ = apply_edits(ctx.deps.draft_md, pairs)
    except MatchError as exc:
        raise ModelRetry(exc.hint) from exc
    ctx.deps.draft_md = new_draft.strip()
    target_chars, target_words = _pinned(ctx.deps, target_chars, target_words)
    report = length_report(
        ctx.deps.draft_md,
        label="the draft",
        target_chars=target_chars,
        target_words=target_words,
    )
    return f"Draft updated ({len(pairs)} edits).\n{report}\n\nCurrent draft:\n{ctx.deps.draft_md}"


# How many times the code sends the model back for a draft outside the band
# before it accepts the draft as it is (the runner then reports the true count).
BAND_RETRIES = 2


def outside_band(md: str, target_chars: int | None, target_words: int | None) -> bool:
    """True when a named target exists and ``md`` is not within 90–100% of it."""
    target = target_chars or target_words
    if not target:
        return False
    m = measure(md)
    value = m.chars if target_chars else m.words
    return not int(target * 0.9) <= value <= int(target)


@summarizer_agent.output_validator
def enforce_band(ctx: RunContext[SummarizerDeps], output: EditorResult) -> EditorResult:
    """The loop is enforced by code, not left to the model: a draft whose
    COUNTED length is outside the band cannot finish — the model is sent back
    with the numbers and the per-section budget. After ``BAND_RETRIES`` the
    draft is accepted and the runner states its real length."""
    deps = ctx.deps
    if output.status != "edited" or deps.draft_md is None:
        return output
    if not outside_band(deps.draft_md, deps.target_chars, deps.target_words):
        return output
    if ctx.retry >= BAND_RETRIES:
        return output
    raise ModelRetry(
        "Not finished — the draft is outside the requested length (counted by "
        "code). Fix it with edit_draft or write_draft, then return the result "
        "again.\n"
        + length_report(
            deps.draft_md,
            label="the draft",
            target_chars=deps.target_chars,
            target_words=deps.target_words,
        )
    )


_ANSWERS_HEADING = (
    "## The user's answers before this summary\n"
    "They decide what stays and what shrinks: a point the user wants kept is "
    "kept with its detail; the space is taken from what they said to reduce, "
    "then from the rest."
)


@summarizer_agent.instructions
def inject_today() -> str:
    return today_line()


@summarizer_agent.instructions
def inject_artifact(ctx: RunContext[SummarizerDeps]) -> str:
    memory_md = ctx.deps.conversation_memory_md
    memory_note = DRAFT_MEMORY_NOTE if ctx.deps.as_draft else _MEMORY_CONTEXT_NOTE
    memory = f"\n{memory_note}\n{memory_md}\n" if memory_md else ""
    if ctx.deps.as_draft:
        memory = f"\n{DRAFT_VALUES_NOTE}{memory}"
    answers = (ctx.deps.answers_md or "").strip()
    if answers:
        memory = f"\n{_ANSWERS_HEADING}\n{answers}\n{memory}"
    target_chars, target_words = ctx.deps.target_chars, ctx.deps.target_words
    report = length_report(
        ctx.deps.artifact_content_md,
        label="the original",
        target_chars=target_chars,
        target_words=target_words,
        aim=AIM_PLAN,
    )
    if ctx.deps.target_percent and target_chars:
        report = (
            f"Size the user chose: {ctx.deps.target_percent}% of the original = "
            f"{target_chars} characters (fixed by code). This is case A — KEEP the "
            "formal parts, condensed; the budgets below include them. The budgets "
            "are your plan for the FIRST draft — they sit under the number on "
            "purpose, because drafts run longer than planned.\n" + report
        )
    elif target_chars or target_words:
        unit = "characters" if target_chars else "words"
        report = (
            f"Length the user asked for (fixed by code): {target_chars or target_words} "
            f"{unit} — if the request says otherwise, follow the request. The "
            "budgets below are your plan for the FIRST draft — they sit under the "
            "number on purpose, because drafts run longer than planned; write each "
            "section to its budget. The formal parts you remove free their share "
            "for the arguments.\n" + report
        )
    return f"""
## The document to shorten
item_id: {ctx.deps.item_id}
Title: {ctx.deps.artifact_title}

{report}

````markdown
{ctx.deps.artifact_content_md}
````

## The request (the user's own words for this document)
{ctx.deps.task}
{memory}"""


# ── Runner ────────────────────────────────────────────────────────────────────


@dataclass
class SummaryOutcome:
    """What the router tool needs: the agent's result, and the new copy when
    one was saved."""

    result: EditorResult
    new_item_id: str | None = None
    wi_seq: int | None = None
    title: str = ""
    kind: str = ""
    subtype: str | None = None
    before: Length | None = None
    after: Length | None = None
    target_chars: int | None = None
    target_words: int | None = None
    target_percent: int | None = None
    # The inserted row, when the copy is a draft of a thread.
    row: dict | None = None

    @property
    def length_line(self) -> str:
        if self.before is None or self.after is None:
            return ""
        line = describe_ar(self.before, self.after)
        target = self.target_chars or self.target_words
        if target:
            value = self.after.chars if self.target_chars else self.after.words
            unit = "حرف" if self.target_chars else "كلمة"
            if self.target_percent and self.target_chars:
                unit = f"حرف = {self.target_percent}% من الأصل"
            if value > target:
                line += f" تنبيه: النسخة أطول من المطلوب ({target} {unit}) بـ{value - target}."
            elif value < int(target * 0.9):
                line += f" تنبيه: النسخة أقصر من المطلوب ({target} {unit}) بـ{target - value}."
        return line


_SOURCE_COLUMNS = (
    "content_md, title, kind, user_id, case_id, agent_family, metadata, describe_query"
)
_REF_COLUMNS = "domain, n, relevance, used, sub_queries, ref_id, item_id, content_word_count"


def _fetch_source(supabase, item_id: str, user_id: str, conversation_id: str | None,
                  *, with_thread: bool = False):
    """The source row in the caller's scope (service-role client: the
    ``user_id`` + ``conversation_id`` filters are the ownership check)."""
    if not user_id:
        return None
    q = (
        supabase.table("workspace_items")
        .select(_SOURCE_COLUMNS + (", draft_thread_id" if with_thread else ""))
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


def resolve_size(
    *,
    task: str,
    target_chars: int | None = None,
    target_words: int | None = None,
    target_percent: int | None = None,
) -> tuple[int | None, int | None, int | None]:
    """``(chars, words, percent)`` — the ONE size of this summary, or all None.

    Pinned by the router first (owner 2026-12-16): characters, then words,
    then a share of the document. Only when the router pinned nothing does
    code read ``task`` (the user's words for THIS document) — a named count
    before a share. Never the raw user message: it may name another
    document's size («اختصر WI-1 إلى 3000 حرف ولخص WI-2»).
    """
    if target_chars and target_chars > 0:
        return int(target_chars), None, None
    if target_words and target_words > 0:
        return None, int(target_words), None
    if target_percent and 0 < int(target_percent) < 100:
        return None, None, int(target_percent)
    chars, words = parse_target(task)
    if chars or words:
        return chars, words, None
    percent = parse_percent(task)
    if percent:
        return None, None, percent
    return None, None, None


# The router's size question for a summary with no size (owner 2026-12-16:
# «تبغاها 50% من الحجم الحالي؟» — 70 / 50 / 30 or anything the user says).
SIZE_CHOICES = (70, 50, 30)
DEFAULT_PERCENT = 50


def size_question(supabase, *, item_id: str, user_id: str,
                  conversation_id: str | None) -> tuple[str, list[dict]]:
    """The size question for one document: ``(text for the router, chips)``.

    Counted by code. A chip names only the share — its label and the prompt it
    pastes («لخّصها إلى N% من حجمها الحالي») carry no count: a count reads as
    a named length, which cuts the formal parts, and the history note shows
    the label to the router when the user answers «الأولى».
    Chips are empty when the document cannot be summarized (the text says why).
    """
    try:
        row = _fetch_source(supabase, item_id, user_id, conversation_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("artifact_summarizer: size fetch failed for %s: %s", item_id, exc)
        row = None
    if not row:
        return "العنصر غير موجود في مساحة العمل أو تم حذفه — لم يتغيّر شيء.", []
    reason = kind_refusal(row.get("kind"))
    if reason:
        return reason, []
    content_md = row.get("content_md") or ""
    if not content_md.strip():
        return "المستند فارغ — لا يوجد ما يُختصر.", []
    now = measure(content_md)
    chips = [
        {
            "kind": "answer",
            "label": f"{p}% من حجمها",
            "prompt": f"لخّصها إلى {p}% من حجمها الحالي",
        }
        for p in SIZE_CHOICES
    ]
    text = (
        "لم يُختصر شيء بعد: المستخدم لم يحدّد حجم الملخص. اسأله في ردّك سؤالاً "
        "قصيراً واحداً عن الحجم الذي يريده من الحجم الحالي، مثل: «تبغاها 50% من "
        "حجمها الحالي؟ أو حدّد نسبة أو عدد حروف أو كلمات». "
        f"الحجم الحالي (محسوب): {now.chars} حرفاً و{now.words} كلمة — اذكره له "
        "كما هو. تحت ردّك أزرار جاهزة بالنِّسب 70% و50% و30% — لا تكتبها في "
        "ردّك، ولا تُعِد استدعاء الأداة في هذه الرسالة."
    )
    return text, chips


def copy_title(title: str) -> str:
    base = (title or "").strip() or "مستند"
    return base if base.endswith(TITLE_SUFFIX) else f"{base} — {TITLE_SUFFIX}"


def _insert_copy(supabase, *, source: dict, source_id: str, user_id: str,
                 conversation_id: str | None, message_id: str | None,
                 content_md: str) -> dict:
    """Insert the shortened copy. Lazy backend import (tests monkeypatch this)."""
    from backend.app.services.workspace_service import create_workspace_item

    metadata = dict(source.get("metadata") or {})
    metadata.pop("revised_from", None)
    metadata["summarized_from"] = source_id
    return create_workspace_item(
        supabase,
        user_id,
        kind=source.get("kind") or "agent_writing",
        created_by="agent",
        title=copy_title(source.get("title") or ""),
        conversation_id=conversation_id,
        case_id=source.get("case_id"),
        message_id=message_id,
        agent_family=source.get("agent_family"),
        content_md=content_md,
        metadata=metadata,
        describe_query=source.get("describe_query"),
    )


def _copy_references(supabase, source_id: str, new_id: str) -> int:
    """Copy the source's ``workspace_item_references`` rows onto the copy so
    its citation markers resolve. Best-effort: a failure leaves the copy
    without a sources panel, never without its text."""
    try:
        resp = (
            supabase.table("workspace_item_references")
            .select(_REF_COLUMNS)
            .eq("wi_id", source_id)
            .execute()
        )
        rows = getattr(resp, "data", None) or []
        if not rows:
            return 0
        supabase.table("workspace_item_references").insert(
            [{**r, "wi_id": new_id} for r in rows]
        ).execute()
        return len(rows)
    except Exception as exc:  # noqa: BLE001
        logger.warning("artifact_summarizer: reference copy %s → %s failed: %s",
                       source_id, new_id, exc)
        return 0


# A stray CJK token now and then (trial 2026-12-16: «ال闭幕» for «الخاتمة»).
_CJK_RE = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]+")


def _clean(text: str | None) -> str | None:
    return _CJK_RE.sub("", text) if text else text


def _failed(text: str) -> SummaryOutcome:
    return SummaryOutcome(result=EditorResult(status="failed", change_summary=text))


async def run_artifact_summarizer(
    supabase,
    *,
    item_id: str,
    user_message: str,
    task: str,
    user_id: str,
    conversation_id: str | None = None,
    conversation_memory_md: str | None = None,
    message_id: str | None = None,
    target_chars: int | None = None,
    target_words: int | None = None,
    target_percent: int | None = None,
    as_draft: bool = False,
    change_label: str | None = None,
    answers_md: str | None = None,
) -> SummaryOutcome:
    """Shorten one artifact into a new workspace item. Never raises.

    ``target_percent``: the share of the document the user picked from the
    router's size question («50% من حجمها»); code turns it into characters of
    the source as the user copies it. A named count wins over it.

    ``target_chars`` / ``target_words``: the length the user named, passed by
    the router as tool arguments (owner 2026-12-16: the number is pinned in
    the tool, not left to the model's reading). Characters win when both come.
    Neither given → code reads it from the request text as a fallback.

    ``as_draft`` (writer_lead_drafts.md §3.2): the copy is the next draft of the
    source's thread, under its own title, labelled ``change_label``;
    ``answers_md`` is what the user answered before the summary.
    """
    try:
        row = (
            _fetch_source(supabase, item_id, user_id, conversation_id, with_thread=True)
            if as_draft
            else _fetch_source(supabase, item_id, user_id, conversation_id)
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("artifact_summarizer: fetch failed for %s: %s", item_id, exc)
        row = None
    if not row:
        return _failed("العنصر غير موجود في مساحة العمل أو تم حذفه — لم يتغيّر شيء.")
    reason = kind_refusal(row.get("kind"))
    if reason:
        return _failed(reason)

    content_md = row.get("content_md") or ""
    if not content_md.strip():
        return _failed("المستند فارغ — لا يوجد ما يُختصر.")

    # وضع السرية: the model sees encoded text (as in the editor); the draft it
    # writes is encoded too and is decoded before the insert (store-real).
    from backend.app.services.masking_service import (
        active_codec, decode_text, persist_new_mappings,
    )
    codec = active_codec()
    enc_content, enc_title = content_md, (row.get("title") or "").strip()
    if codec is not None:
        try:
            enc_content = codec.encode(enc_content)
            enc_title = codec.encode(enc_title)
        except Exception:  # noqa: BLE001
            logger.debug("artifact_summarizer: encode failed", exc_info=True)
        persist_new_mappings(supabase, str(user_id), codec)

    target_chars, target_words, percent = resolve_size(
        task=task, target_chars=target_chars,
        target_words=target_words, target_percent=target_percent,
    )
    if not (target_chars or target_words or percent):
        # The router asks first (size_question); a run that still arrives with
        # no size gets the default share — never an open-ended loop (trial
        # 2026-12-16: no number → 9 rewrites, failed at 303 s).
        percent = DEFAULT_PERCENT
    before = measure(content_md)
    if percent:
        target_chars = max(round(before.chars * percent / 100), 1)
    elif (target_chars and before.chars <= target_chars) or (
        target_words and before.words <= target_words
    ):
        # Already within the size: decided by code, before any model call — a
        # target above the document would push the model to pad it.
        unit = f"{target_chars} حرف" if target_chars else f"{target_words} كلمة"
        return SummaryOutcome(
            result=EditorResult(
                status="no_change",
                change_summary=(
                    f"المستند في حدود الطول المطلوب ({unit}) أصلاً — لم تُنشأ نسخة جديدة."
                ),
            ),
            before=before,
        )
    deps = SummarizerDeps(
        supabase=supabase,
        item_id=item_id,
        artifact_title=enc_title,
        artifact_content_md=enc_content,
        user_message=user_message,
        task=task,
        user_id=str(user_id),
        conversation_id=conversation_id,
        conversation_memory_md=conversation_memory_md,
        target_chars=target_chars,
        target_words=target_words,
        target_percent=percent,
        answers_md=answers_md,
        as_draft=as_draft,
    )
    try:
        run = await run_tracked(
            summarizer_agent,
            user_message,
            deps=deps,
            stage="artifact_editor.summarize",
            slot="artifact_editor",
            agent_family="editing",
            usage_limits=SUMMARY_LIMITS,
        )
        output = getattr(run, "output", None)
    except Exception as exc:  # noqa: BLE001
        logger.error("artifact_summarizer: run failed for %s: %s", item_id, exc, exc_info=True)
        if not deps.draft_md:
            return _failed("تعذّر الاختصار بسبب خطأ تقني — لم يتغيّر شيء. يمكن إعادة المحاولة.")
        # The run broke after a whole draft existed (a usage limit, a run of
        # failed edits): the last draft is a complete document — keep it; the
        # length line states its real size against the request.
        output = EditorResult(
            status="edited",
            change_summary=(
                "اختُصر المستند في نسخة جديدة، وتوقّف المحرّر قبل إتمام ضبط الطول "
                "فحُفظت آخر مسودة كاملة."
            ),
        )

    if not isinstance(output, EditorResult):
        return _failed("تعذّر الاختصار: مخرَج المحرّر غير صالح — لم يتغيّر شيء.")
    output = output.model_copy(update={
        "change_summary": _clean(output.change_summary) or "",
        "assumptions": _clean(output.assumptions),
    })
    if output.status != "edited":
        return SummaryOutcome(result=output, before=before)
    if not deps.draft_md:
        return _failed("تعذّر الاختصار: لم يُكتب نص مختصر — لم يتغيّر شيء.")

    draft = decode_text(codec, deps.draft_md, emit=False) if codec is not None else deps.draft_md
    after = measure(draft)
    if after.chars >= before.chars:
        return _failed(
            f"لم تنتج نسخة أقصر من الأصل ({before.chars} حرفاً) — لم يُنشأ مستند جديد."
        )

    try:
        if as_draft:
            from agents.artifact_editor.drafts import insert_next_draft

            new_row = insert_next_draft(
                supabase, source=row, source_id=item_id, user_id=str(user_id),
                conversation_id=conversation_id, message_id=message_id,
                content_md=draft, change_label=change_label, origin_key="summarized_from",
            )
        else:
            new_row = _insert_copy(
                supabase,
                source=row,
                source_id=item_id,
                user_id=str(user_id),
                conversation_id=conversation_id,
                message_id=message_id,
                content_md=draft,
            )
    except Exception as exc:  # noqa: BLE001
        logger.error("artifact_summarizer: insert failed for %s: %s", item_id, exc, exc_info=True)
        return _failed("تعذّر حفظ النسخة المختصرة — لم يتغيّر شيء. يمكن إعادة المحاولة.")
    new_id = str(new_row.get("item_id") or "")
    if not new_id:
        return _failed("تعذّر حفظ النسخة المختصرة — لم يتغيّر شيء.")
    _copy_references(supabase, item_id, new_id)

    return SummaryOutcome(
        result=output,
        new_item_id=new_id,
        wi_seq=new_row.get("wi_seq"),
        title=new_row.get("title") or copy_title(row.get("title") or ""),
        kind=(new_row.get("kind") if as_draft else None) or row.get("kind") or "agent_writing",
        row=new_row if as_draft else None,
        subtype=(row.get("metadata") or {}).get("subtype"),
        before=before,
        after=after,
        target_chars=target_chars,
        target_words=target_words,
        target_percent=percent,
    )


__all__ = [
    "SummarizerDeps",
    "SummaryOutcome",
    "SUMMARY_LIMITS",
    "summarizer_agent",
    "run_artifact_summarizer",
    "copy_title",
    "enforce_band",
    "resolve_size",
    "size_question",
    "SIZE_CHOICES",
    "outside_band",
    "BAND_RETRIES",
]
