"""edit_artifact — router tool for surgical edits on one workspace artifact.

The router's context is summaries only; it must never load full artifacts to
do edit work itself. For a clearly-scoped surgical edit (substitute a term,
delete a specific clause, fix a name/number/date) this tool resolves the
``WI-{seq}`` alias and hands off to the Layer-3 ``artifact_editor`` agent
(``agents/artifact_editor``), which gets the whole document injected, reasons
about EVERY location the request touches — including Arabic
grammatical-agreement ripples — and applies one atomic ``edit_supabase_md``
batch in-place (``prev_content_md`` snapshot = one-level undo). The router
pays only the tool-return summary, which it uses to brief the user.

Design + rationale: ``.claude/plans/artifact_editor.md``. Pattern mirrors
``save_memo``: protocol deps contract, deps sinks, lazy heavy import inside
the tool body, ``register_*`` entry point, Arabic LLM-facing docstring.

Parallel fan-out is free: the router model emits 2–3 ``edit_artifact`` calls
in one response (max 3); pydantic-ai runs them concurrently and each editor
owns one ``item_id``, so the optimistic locks never collide.

Failure contract: EVERY failure — unknown/malformed alias, missing item,
wrong kind, LLM error — is returned as a plain Arabic string, never a
``ModelRetry``. House rule for router tools (cf. ``unfold_workspace_item``
returning ``""`` on a miss, ``save_memo`` returning a no-op string): the
router should brief the user or pick a better alias on its NEXT model turn,
not burn tool-retry budget; it also keeps TestModel smoke runs completing.

Registration::

    from agents.tool_repository.edit_artifact import register_edit_artifact
    register_edit_artifact(agent)   # deps must satisfy HasEditorContext
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Protocol, runtime_checkable

from pydantic_ai import Agent, RunContext

from agents.tool_repository.handback_guard import hide_edit_on_handback_or_search_first

from agents.utils.conversation_memory import render_conversation_memory

logger = logging.getLogger(__name__)


@runtime_checkable
class HasEditorContext(Protocol):
    """Structural deps contract for the ``edit_artifact`` tool.

    ``RouterDeps`` satisfies this. Kept loose (``object`` for the client) to
    avoid a hard supabase import here. ``pending_sse_events`` is a mutable
    sink: the tool appends ``workspace_item_updated`` events that
    ``run_router`` returns and ``_route`` drains (panel refresh).

    ``conversation_memory`` (encoded entries) is read with ``getattr``, not
    declared here: only ``RouterDeps`` carries it.
    """

    supabase: object
    user_id: str
    user_message: str
    wi_alias_map: dict
    pending_sse_events: list


# ── Alias resolution ──────────────────────────────────────────────────────────
# Duplicated from ``agents/router/router.py::_resolve_wi_alias`` ON PURPOSE:
# router.py will import ``register_edit_artifact`` from THIS module in the
# wiring wave, so importing the helper back from agents.router.router would
# create a circular import. The helper is small and stable (migration 052);
# keep the two copies in sync if the alias scheme ever changes.

_WI_ALIAS_RE = re.compile(r"^WI-(\d+)$", re.IGNORECASE)
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _resolve_wi_alias(alias: str, alias_map: dict[int, str]) -> str | None:
    """Resolve ``"WI-{seq}"`` → workspace_items.item_id UUID.

    Returns the UUID on success, ``None`` if the alias is malformed or its
    seq is not in the conversation's alias map. A raw UUID is accepted ONLY
    when it is one of this conversation's own items (a value of
    ``alias_map``) — mirrors the router's resolver. A verbatim UUID from
    anywhere else would let a steered router edit another user's document
    through the service-role client (code review 2026-09-25 A4).
    """
    if not alias:
        return None
    s = alias.strip()
    m = _WI_ALIAS_RE.match(s)
    if m:
        try:
            seq = int(m.group(1))
        except ValueError:
            return None
        return alias_map.get(seq)
    if _UUID_RE.match(s):
        lowered = s.lower()
        for item_id in alias_map.values():
            if item_id and str(item_id).lower() == lowered:
                return str(item_id)
        return None
    return None


# ── WI preview lock (.claude/plans/wi_preview_lock.md §1.3) ───────────────────
# The editor reads AND rewrites the whole stored body, so on a preview-locked
# item it would quote the hidden part back in its change summary and could move
# it into the visible preview («انقل الخلاصة إلى البداية»). Same rule as a body
# PATCH from the workspace (402): a locked item is not edited. Only RouterDeps
# carries ``wi_lock_policy`` (None when the flag is off or the user is paid), so
# every other caller is untouched. Per-user state lives in this tool RESULT,
# never in the docstring (prompt caching).

_LOCK_COLUMNS = "kind, created_by, created_at, metadata, created_while_paid"

_LOCKED_EDIT = (
    "〔[نظام] PLAN LOCK — DELIBERATE, NOT AN ERROR. {wi} is preview-locked on "
    "this user's free plan, so it cannot be edited — the same rule as editing it "
    "in the workspace. Nothing was changed. Tell the user plainly that editing "
    "the full document is on the paid plans and offer upgrading, e.g. «تعديل هذا "
    "المستند متاح في الباقات المدفوعة — يمكنك الترقية لتعديله كاملاً». Never "
    "apologise for a technical problem.〕"
)


def _is_preview_locked(supabase, item_id: str, user_id: str, policy) -> bool:
    """The shared lock decision for one item. Fails CLOSED (True) when the row
    cannot be read — the same reading as the paid lookup's "treat as free"."""
    from shared.workspace.preview_lock import is_locked

    try:
        resp = (
            supabase.table("workspace_items")
            .select(_LOCK_COLUMNS)
            .eq("item_id", item_id)
            .eq("user_id", user_id)
            .is_("deleted_at", "null")
            .maybe_single()
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("edit_artifact: lock lookup failed for %s (refused): %s", item_id, exc)
        return True
    row = getattr(resp, "data", None) if resp else None
    if not row:
        return False          # missing / not this user's — the editor says so itself
    return is_locked(row, policy)


# ── paid-only documents (owner 2026-11-25) ──────────────────────────────────
# The writer and its editor belong to the paid plans. A free / marketing_*
# user's existing documents stay as they are (readable, copyable) — only the
# AI edit is refused. Same note shape as the lock above.

_PAID_ONLY_EDIT = (
    "〔[نظام] PLAN LOCK — DELIBERATE, NOT AN ERROR. Editing documents is on the "
    "paid plans only and this user is not on one, so {wi} was not changed. Tell "
    "the user plainly, e.g. «تعديل المستندات وكتابتها متاح في الباقات المدفوعة "
    "— يمكنك نسخ النص وتعديله بنفسك، أو الاشتراك في إحدى الباقات المدفوعة». "
    "Never apologise for a technical problem.〕"
)


# ── Shared gate (edit_artifact + summarize_artifact) ──────────────────────────


async def _resolve_and_gate(ctx: RunContext, target_wi: str, tool: str) -> tuple[str | None, str | None]:
    """``(item_id, None)`` when the tool may run, else ``(None, refusal)``.

    The same checks, in the same order, for both editor tools: the alias must be
    this conversation's, a preview-locked item is not read whole, and the editor
    belongs to the paid plans. Every refusal is a plain string (router-tool
    house rule — see the module docstring).
    """
    item_id = _resolve_wi_alias(target_wi, ctx.deps.wi_alias_map or {})
    if not item_id:
        # Plain string, NOT ModelRetry — router-tool house rule (see module
        # docstring). The router fixes the alias on its next turn.
        return None, (
            f"العنصر {target_wi} غير موجود في هذه المحادثة. "
            f"استخدم رمزاً من الملخصات (WI-1, WI-2, ...) وأعد استدعاء الأداة."
        )

    lock_policy = getattr(ctx.deps, "wi_lock_policy", None)
    if lock_policy is not None and await asyncio.to_thread(
        _is_preview_locked,
        ctx.deps.supabase,
        item_id,
        str(getattr(ctx.deps, "user_id", "") or ""),
        lock_policy,
    ):
        logger.info("%s: %s is preview-locked — refused", tool, target_wi)
        return None, _LOCKED_EDIT.format(wi=target_wi)

    from shared.quota import paid_feature_access

    access = await paid_feature_access(
        ctx.deps.supabase, str(getattr(ctx.deps, "user_id", "") or "")
    )
    if not access.allowed:
        logger.info("%s: paid-only gate refused %s", tool, target_wi)
        sink = getattr(ctx.deps, "pending_sse_events", None)
        if isinstance(sink, list) and not any(
            e.get("type") == "paid_feature_gated" for e in sink
        ):
            sink.append({"type": "paid_feature_gated", **access.event_payload("writer")})
        return None, _PAID_ONLY_EDIT.format(wi=target_wi)

    return item_id, None


def _memory_arg(ctx: RunContext) -> dict:
    """The conversation memory kwarg, passed only when there is one: a
    conversation with no memory makes the same call as before."""
    memory_md = render_conversation_memory(getattr(ctx.deps, "conversation_memory", None))
    return {"conversation_memory_md": memory_md} if memory_md else {}


# ── Pydantic AI tool ──────────────────────────────────────────────────────────


def register_edit_artifact(agent: Agent) -> None:
    """Register the ``edit_artifact`` tool on a Pydantic AI agent.

    The agent's deps must structurally satisfy :class:`HasEditorContext`.
    The tool appends ``workspace_item_updated`` events to
    ``deps.pending_sse_events``; ``run_router`` returns them to ``_route``
    which forwards them down the SSE stream (panel refresh).
    """

    # Withheld on the router's talk-only hand-back turn, and from a user with no
    # search yet (البحث أولاً) — handback_guard.py.
    @agent.tool(prepare=hide_edit_on_handback_or_search_first)
    async def edit_artifact(
        ctx: RunContext[HasEditorContext],
        target_wi: str,
        task: str,
    ) -> str:
        """نفّذ تعديلاً جراحياً محدد النطاق على عنصر موجود في مساحة العمل.

        استخدم هذه الأداة للتعديلات الجراحية الواضحة على عنصر موجود: استبدال
        لفظ، حذف بند محدد، تصحيح اسم أو رقم أو تاريخ، إعادة صياغة جملة
        بعينها. المحرّر يستلم المستند كاملاً ويعالج كل المواضع المتأثرة بما
        فيها التطابق النحوي حولها. لا تستخدمها للتغييرات الهيكلية (إضافة قسم،
        إعادة هيكلة، تفصيل أوسع) ولا لما يحتاج مصادر قانونية جديدة — تلك توجّه
        إلى متخصص الكتابة.

        عند تعديل أكثر من عنصر، استدعِ الأداة مرة لكل عنصر في نفس الرد
        (بحد أقصى 3 عناصر).

        Args:
            target_wi: رمز العنصر المستهدف من الملخصات (مثل «WI-3»).
            task: اقتبس كلمات المستخدم المتعلقة بهذا العنصر **حرفياً** ولا
                تُعِد صياغتها — اقتطع فقط الجزء الخاص بهذا العنصر إن كان
                الطلب يشمل عدة عناصر.

        Returns:
            ملخص عربي للتغيير (ماذا تغيّر وأين وكم موضعاً) لتُبلغ به
            المستخدم، أو شرح لعدم التغيير / سبب الفشل، أو تنبيه بأن رمز
            العنصر غير صالح (استخدم رمزاً من الملخصات وأعد الاستدعاء).
        """
        item_id, refusal = await _resolve_and_gate(ctx, target_wi, "edit_artifact")
        if refusal:
            return refusal

        # Lazy import: keeps this module import-light (the editor package pulls
        # the model registry + tracking) and lets tests monkeypatch
        # ``agents.artifact_editor.run_artifact_editor``.
        from agents.artifact_editor import run_artifact_editor

        memory_arg = _memory_arg(ctx)

        # Ownership is re-checked inside the editor (user_id + conversation_id
        # filters on the fetch AND the write) — the alias map above is the
        # first gate, not the only one.
        result = await run_artifact_editor(
            ctx.deps.supabase,
            item_id=item_id,
            user_message=(getattr(ctx.deps, "user_message", "") or ""),
            task=task,
            user_id=str(getattr(ctx.deps, "user_id", "") or ""),
            conversation_id=(getattr(ctx.deps, "conversation_id", None) or None),
            **memory_arg,
        )

        if result.status == "edited":
            # Sink drained by run_router → _route → SSE: refresh the panel.
            ctx.deps.pending_sse_events.append(
                {"type": "workspace_item_updated", "item_id": item_id}
            )
            summary = result.change_summary
            if result.assumptions:
                summary = f"{summary}\n(افتراضات المحرّر: {result.assumptions})"
            # Prefix with the alias so the router can attribute multi-artifact
            # edits when briefing the user.
            return f"[{target_wi}] {summary}"

        # no_change / failed: return the explanation plainly — the router
        # briefs the user; retrying would not change the outcome.
        return result.change_summary


def register_summarize_artifact(agent: Agent) -> None:
    """Register ``summarize_artifact`` (editor_summarize.md D2/D3).

    Runs the editor's summary mode on one written item and saves the result as
    a NEW item; the original is untouched. Side effects mirror ``save_memo``:
    the new alias + a summary card go into the deps (so the router can name the
    new WI-N), and a ``workspace_item_created`` event goes to
    ``pending_sse_events`` (card + ``messages.artifact_ids``).
    """

    @agent.tool(prepare=hide_edit_on_handback_or_search_first)
    async def summarize_artifact(
        ctx: RunContext[HasEditorContext],
        target_wi: str,
        task: str,
        target_chars: int | None = None,
        target_words: int | None = None,
        target_percent: int | None = None,
    ) -> str:
        """لخّص مستنداً مكتوباً من مساحة العمل أو اختصره في نسخة جديدة مختصرة.

        استخدمها حين يطلب المستخدم تلخيص مستند كتبناه أو اختصاره أو تقصيره،
        بطول محدد أو بدونه: «لخصها»، «اختصرها»، «قصّرها»، «اختصرها إلى ٥٠٠٠
        حرف»، «خلّها في حدود ٨٠٠ كلمة». المحرّر يعدّ الحروف والكلمات بدقة،
        ويحفظ النتيجة عنصراً جديداً ويبقى الأصل كما هو. ليست لتطويل مستند أو
        تفصيله (تلك للكتابة)، ولا لتقارير البحث، ولا لملفات المستخدم المرفوعة.
        إن لم يحدّد المستخدم حجماً فلا تختصر الأداة شيئاً بعد: تُعيد سؤالاً عن
        الحجم تطرحه عليه، وتظهر تحته أزرار 70% و50% و30%.

        Args:
            target_wi: رمز المستند المراد اختصاره من الملخصات (مثل «WI-3»).
            task: اقتبس كلمات المستخدم المتعلقة بهذا المستند **حرفياً**، ومعها
                الطول الذي طلبه إن ذكره — لا تُعد صياغتها ولا تقدّر رقماً لم يقله.
            target_chars: عدد الحروف الذي حدده المستخدم إن طلب الطول بالحروف
                («٥٠٠٠ حرف» → 5000). يُثبَّت داخل الأداة فلا يُنهي المحرّر قبل
                أن يبلغه. اتركه فارغاً إن لم يذكر المستخدم رقماً بالحروف.
            target_words: عدد الكلمات الذي حدده المستخدم إن طلب الطول بالكلمات
                («٨٠٠ كلمة» → 800). مرّر أحد الحقلين فقط، وإذا صحّح المستخدم
                طلباً سابقاً («عفوا ٥٠٠٠ حرف») فمرّر الرقم المصحَّح بوحدته.
            target_percent: النسبة من حجم المستند الحالي التي اختارها المستخدم
                («50% من حجمها» → 50، «النص» → 50، «الثلث» → 33، «الربع» → 25).
                الكود يحوّلها إلى عدد حروف. لا تمرّرها مع target_chars أو
                target_words.

        Returns:
            رمز النسخة الجديدة وملخص عربي لما بقي وما حُذف وطولها قبل وبعد
            (أرقام محسوبة) لتُبلغ بها المستخدم، أو سبب عدم الاختصار.
        """
        item_id, refusal = await _resolve_and_gate(ctx, target_wi, "summarize_artifact")
        if refusal:
            return refusal

        from agents.artifact_editor.summarize import (
            resolve_size, run_artifact_summarizer, size_question,
        )

        user_message = getattr(ctx.deps, "user_message", "") or ""
        if resolve_size(
            task=task, target_chars=target_chars,
            target_words=target_words, target_percent=target_percent,
        ) == (None, None, None):
            # No size anywhere (owner 2026-12-16): ask, with code-built choices.
            text, chips = await asyncio.to_thread(
                size_question,
                ctx.deps.supabase,
                item_id=item_id,
                user_id=str(getattr(ctx.deps, "user_id", "") or ""),
                conversation_id=(getattr(ctx.deps, "conversation_id", None) or None),
            )
            sink = getattr(ctx.deps, "pending_next_steps", None)
            if chips and isinstance(sink, list):
                sink[:] = chips
            return text

        outcome = await run_artifact_summarizer(
            ctx.deps.supabase,
            item_id=item_id,
            user_message=user_message,
            task=task,
            user_id=str(getattr(ctx.deps, "user_id", "") or ""),
            conversation_id=(getattr(ctx.deps, "conversation_id", None) or None),
            message_id=(getattr(ctx.deps, "message_id", None) or None),
            target_chars=target_chars,
            target_words=target_words,
            target_percent=target_percent,
            **_memory_arg(ctx),
        )
        result = outcome.result
        if not outcome.new_item_id:
            # no_change / failed: nothing was created; brief the user.
            line = ""
            if result.status == "no_change" and outcome.before is not None:
                line = (
                    f"\nطول المستند الحالي (محسوب): {outcome.before.chars} حرفاً "
                    f"و{outcome.before.words} كلمة."
                )
            return result.change_summary + line

        # The size chips belong to a question; a finished summary has none.
        sink = getattr(ctx.deps, "pending_next_steps", None)
        if isinstance(sink, list):
            sink.clear()

        new_alias = "العنصر الجديد"
        if outcome.wi_seq is not None:
            new_alias = f"WI-{outcome.wi_seq}"
            try:
                ctx.deps.wi_alias_map[int(outcome.wi_seq)] = outcome.new_item_id
                summaries = getattr(ctx.deps, "workspace_item_summaries", None)
                if isinstance(summaries, list):
                    # وضع السرية: the router reads summaries ENCODED (as
                    # context.py builds them); the copy's title is the real one.
                    from backend.app.services.masking_service import (
                        active_codec, encode_active, persist_new_mappings,
                    )
                    summaries.append({
                        "item_id": outcome.new_item_id,
                        "wi_seq": outcome.wi_seq,
                        "kind": outcome.kind,
                        "title": encode_active(outcome.title or ""),
                        "summary": f"نسخة مختصرة من {target_wi}.",
                    })
                    persist_new_mappings(
                        ctx.deps.supabase, str(getattr(ctx.deps, "user_id", "") or ""),
                        active_codec(),
                    )
            except Exception:  # noqa: BLE001 — sinks are best-effort
                logger.debug("summarize_artifact: alias/summary injection failed", exc_info=True)

        event = {
            "type": "workspace_item_created",
            "item_id": outcome.new_item_id,
            "kind": outcome.kind,
            "title": outcome.title,
            "created_by": "agent",
        }
        if outcome.subtype is not None:
            event["subtype"] = outcome.subtype
        ctx.deps.pending_sse_events.append(event)

        text = (
            f"[{new_alias}] نسخة مختصرة جديدة من {target_wi} (الأصل {target_wi} "
            f"لم يتغيّر). {result.change_summary}\n{outcome.length_line}"
        )
        if result.assumptions:
            text = f"{text}\n(افتراضات المحرّر: {result.assumptions})"
        return text


__all__ = [
    "register_edit_artifact",
    "register_summarize_artifact",
    "HasEditorContext",
]
