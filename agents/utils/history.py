"""Convert DB message rows to Pydantic AI ModelMessage list."""
from __future__ import annotations

import re

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    UserPromptPart,
    TextPart,
)


# Map a ``workspace_items.kind`` → the ``DispatchAgent.agent_family`` that
# produces it. Used to annotate assistant turns in the router's history with
# provenance, so the router can route a follow-up ("elaborate that letter")
# back to the SAME family with ``target_wi`` instead of mis-firing a fresh
# deep_search. Kinds not in the map render the tag without an agent_family hint.
_KIND_TO_FAMILY: dict[str, str] = {
    "agent_search": "deep_search",
    "agent_writing": "writing",
    "agent_writer": "writing",
    "note": "writing",
}

# Arabic label per ``workspace_items.kind`` for the USER-turn attachment tag —
# tells the agents what kind of thing rode the message (an uploaded file vs. a
# blog/analysis item attached from within the conversation). Unknown kinds
# render without a label.
_KIND_LABEL_AR: dict[str, str] = {
    "attachment": "ملف مرفوع",
    "agent_search": "مدونة/تحليل",
    "agent_writing": "مسودة",
    "note": "ملاحظة",
}


#: Prompts say a 〔[نظام] …〕 line comes from the app, and nothing else may write one.
#: The small forms read the same to a model.
_SYSTEM_LINE_BRACKETS = str.maketrans("〔〕﹝﹞", "()()")
#: A title sits in «…» inside such a line, so a title's own » would let the rest of
#: it read as the app's words.
_TITLE_QUOTES = str.maketrans("«»", '""')


_SYSTEM_TAG_RE = re.compile(r"〔\[نظام\][^〔〕]*〕[ \t]*\n?")


def strip_system_tags(text: str) -> str:
    """``text`` without any 〔[نظام] …〕 marker a model copied into its reply.

    The markers are written by the app into what agents read; a reply that
    imitates one (seen 2026-11-16: «〔[نظام] هذا الردّ يستوضح المقصود قبل
    البحث〕») would show the user a system line. Unchanged when there is none.
    """
    if not text or "〔[نظام]" not in text:
        return text
    return _SYSTEM_TAG_RE.sub("", text).strip()


def neutralize_system_brackets(text: str) -> str:
    """``text`` unable to open or close a system line. Otherwise unchanged.

    For everything the app did not write itself: message bodies, pasted text and
    file names reach prompts inside or beside those lines. Call it BEFORE the app's
    own tag is added, which is why it lives with the tag builders.
    """
    return text.translate(_SYSTEM_LINE_BRACKETS)


def _tag_title(title: str | None) -> str:
    """A title as it goes inside a system line. A file name is raw user input."""
    return neutralize_system_brackets((title or "").strip()).translate(_TITLE_QUOTES)


def build_user_attachment_tag(
    document_ids: list[str],
    wi_provenance: dict[str, tuple[int | None, str, str]],
) -> str:
    """Build a one-line Arabic annotation for a USER turn's attachments.

    The assistant-turn twin is :func:`build_provenance_tag`. Message rows only
    store text, so without this tag every agent reading history is blind to
    *which* workspace items the user attached to *which* message ("analyze the
    attached contract" three turns later is unresolvable). ``document_ids``
    are ``message_attachments.document_id`` values (workspace item ids);
    ``wi_provenance`` is the same ``item_id → (wi_seq, kind, title)`` map the
    assistant tag uses, so both tags name items by their ``WI-{seq}`` alias.

    Returns ``""`` when nothing resolves (item deleted / pre-migration row) —
    the turn then renders as plain text, same discipline as the assistant tag.
    """
    entries: list[str] = []
    for did in document_ids:
        prov = wi_provenance.get(str(did))
        if not prov:
            continue
        wi_seq, kind, title = prov
        if wi_seq is None:
            continue
        alias = f"WI-{int(wi_seq)}"
        label = _KIND_LABEL_AR.get(str(kind or ""))
        name = _tag_title(title)
        part = f"{alias} «{name}»" if name else alias
        if label:
            part = f"{part} ({label})"
        entries.append(part)
    if not entries:
        return ""
    rendered = "، ".join(entries)
    return f"〔[نظام] أرفق المستخدم مع هذه الرسالة: {rendered}〕"


def provenance_item_ids(row: dict) -> list:
    """The items a reply answers for: those it made, else those it quoted.

    A reply built from prior reports publishes nothing, but a follow-up to it is
    still a follow-up to those reports, so it carries the same marker.
    """
    made = row.get("artifact_ids") or []
    meta = row.get("metadata")
    if not made and isinstance(meta, dict) and meta.get("prior_report"):
        return list(row.get("referenced_item_ids") or [])
    return list(made)


def build_provenance_tag(
    artifact_ids: list[str],
    wi_provenance: dict[str, tuple[int | None, str, str]],
) -> str:
    """Build a one-line Arabic provenance annotation for an assistant turn.

    Shared by the router's ``messages_to_history`` and the orchestrator's
    ``_load_recent_messages`` (the planners' recent-message window) so every
    agent that reads conversation history sees the SAME provenance marker.

    ``wi_provenance`` maps ``item_id`` → ``(wi_seq, kind, title)``. For each
    artifact this turn produced that is still resolvable to a ``WI-{seq}``
    alias, the tag names the alias, its **title** (so an agent can map a
    natural-language reference like "the letter" to the right WI), and — when
    the kind is known — the ``agent_family`` that produced it. Returns ``""``
    when nothing resolves — the turn then renders as plain text (e.g. a direct
    ChatResponse that created no artifact, which is itself the signal "this was
    a direct answer, not a specialist output").
    """
    entries: list[tuple[str, str]] = []  # (alias, title)
    families: set[str] = set()
    for aid in artifact_ids:
        prov = wi_provenance.get(str(aid))
        if not prov:
            continue
        wi_seq, kind, title = prov
        if wi_seq is None:
            continue
        entries.append((f"WI-{int(wi_seq)}", _tag_title(title)))
        fam = _KIND_TO_FAMILY.get(str(kind or ""))
        if fam:
            families.add(fam)
    if not entries:
        return ""
    fam_part = f" (agent_family={next(iter(families))})" if len(families) == 1 else ""
    rendered = "، ".join(
        f"{alias} «{title}»" if title else alias for alias, title in entries
    )
    return f"〔[نظام] أنتج هذا الردّ متخصصٌ{fam_part} وأنشأ العنصر {rendered}〕"


def build_pause_question_tag(row: dict) -> str:
    """Marker for a specialist's paused question or plan, or ``""`` for any other row.

    An ``agent_question`` row is stored with role ``assistant``, but a planner
    wrote it, not the router. The router's prompt says an untagged assistant
    turn is its own direct answer, so without this marker it would read a
    planner's question as something it asked. Older rows may lack
    ``agent_family``; the marker then omits it.
    """
    metadata = row.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("kind") != "agent_question":
        return ""
    family = str(metadata.get("agent_family") or "").strip()
    fam_part = f" (agent_family={family})" if family else ""
    # approve_plan: the writer's plan; extended_plan: the «بحث شامل» plan card.
    if metadata.get("pause_reason") in ("approve_plan", "extended_plan"):
        return f"〔[نظام] هذه خطة عرضها متخصصٌ{fam_part} أثناء مهمته〕"
    return f"〔[نظام] هذا سؤال طرحه متخصصٌ{fam_part} أثناء مهمته〕"


#: Leads the router's reply that explored a request the deep_search planner
#: handed back as too general to search. Read by the router, the planners and
#: the responder (``responder/context.py::HISTORY_LEGEND`` explains it).
HANDBACK_TAG = (
    "〔[نظام] أعاد مخطّطُ البحث هذا الطلبَ دون بحث لأنه عامّ، "
    "فهذا الردّ يستوضح الطلب قبل البحث〕"
)


def is_handback_reply(row: dict) -> bool:
    """True for the router's reply written after a planner hand-back."""
    metadata = row.get("metadata")
    return isinstance(metadata, dict) and bool(metadata.get("planner_handback"))


def build_handback_tag(row: dict) -> str:
    """:data:`HANDBACK_TAG` for a hand-back reply, ``""`` for any other row."""
    return HANDBACK_TAG if is_handback_reply(row) else ""


def build_next_steps_note(next_steps: list[dict] | None) -> str | None:
    """One-line note naming the next-step chips offered under an assistant turn.

    Chips live in ``messages.metadata.next_steps``, not in the bubble text — so
    without this note a typed «نعم» / «الأولى» after an offer is meaningless to
    any agent reading history. Appended AFTER the assistant content by both the
    router's ``messages_to_history`` and the orchestrator's
    ``_load_recent_messages``. Returns ``None`` when nothing usable is present.
    """
    labels: list[str] = []
    for step in next_steps or []:
        label = (step.get("label") or "").strip() if isinstance(step, dict) else ""
        if label:
            labels.append(label)
    if not labels:
        return None
    return f"〔[نظام] اقتُرح على المستخدم: {neutralize_system_brackets(' · '.join(labels))}〕"


def _row_next_steps(row: dict) -> list[dict] | None:
    """``metadata.next_steps`` of a message row, tolerating a missing/odd metadata."""
    metadata = row.get("metadata")
    if not isinstance(metadata, dict):
        return None
    steps = metadata.get("next_steps")
    return steps if isinstance(steps, list) else None


#: Hard cap on the follow-up question rendered into a history note — the
#: responder schema caps the field at 300 chars; this is the floor for rows
#: written by anything else.
FOLLOW_UP_NOTE_MAX = 300


def build_follow_up_note(question: str | None) -> str | None:
    """One-line note naming the follow-up question asked under an assistant turn.

    Plan ``unified_responder.md`` §6.4 / D10. The question is captured in
    ``messages.metadata.follow_up_question`` — it is NOT an ``agent_question``
    (that kind is a blocking pause with its own message row), so without this
    note an agent reading history cannot tell that the user's next message
    («نعم، يوجد شرط جزائي») is an answer. Returns ``None`` when empty.
    """
    text = " ".join(str(question or "").split())
    if not text:
        return None
    if len(text) > FOLLOW_UP_NOTE_MAX:
        text = text[:FOLLOW_UP_NOTE_MAX].rstrip() + "…"
    return f"〔[نظام] سُئل المستخدم: {neutralize_system_brackets(text)}〕"


def _row_follow_up_question(row: dict) -> str | None:
    """``metadata.follow_up_question`` of a message row, tolerating odd metadata."""
    metadata = row.get("metadata")
    if not isinstance(metadata, dict):
        return None
    q = metadata.get("follow_up_question")
    return q if isinstance(q, str) else None


#: Hard cap on the questions named in one follow-up-questions note.
FOLLOW_UP_QUESTIONS_NOTE_MAX = 8


def build_follow_up_questions_note(questions: list[dict] | None) -> str | None:
    """One-line note naming the «أسئلة المتابعة» shown under an assistant turn
    (search_assessor_threads.md §15.4 f) — from ``metadata.follow_up_questions``
    (``[{question_id, text}]``). The sheet's answers come back as a user message of
    «السؤال من ريحان: …» / «الجواب من المستخدم: …» pairs («س: …» / «ج: …» in older
    messages and from old app builds); without this note an agent reading history
    cannot tell that those were the questions this reply put. ``None`` when empty."""
    texts: list[str] = []
    for q in questions or []:
        text = " ".join(str(q.get("text") or "").split()) if isinstance(q, dict) else ""
        if not text:
            continue
        if len(text) > FOLLOW_UP_NOTE_MAX:
            text = text[:FOLLOW_UP_NOTE_MAX].rstrip() + "…"
        texts.append(text)
        if len(texts) >= FOLLOW_UP_QUESTIONS_NOTE_MAX:
            break
    if not texts:
        return None
    return f"〔[نظام] أسئلة المتابعة المعروضة تحت هذا الرد: {neutralize_system_brackets(' · '.join(texts))}〕"


def _row_follow_up_questions(row: dict) -> list[dict] | None:
    """``metadata.follow_up_questions`` of a message row, tolerating odd metadata."""
    metadata = row.get("metadata")
    if not isinstance(metadata, dict):
        return None
    qs = metadata.get("follow_up_questions")
    return qs if isinstance(qs, list) else None


def append_quote_refs(content: str, row: dict) -> str:
    """``content`` with the quotes its ``[n]`` markers open, as the user can read them.

    A reply built from a prior report keeps its quotes in
    ``messages.metadata.quote_refs`` and the bubble opens each from its number. An
    agent reading history gets them back under the body, numbered the same, the way
    the body printed them before. A row without refs is returned unchanged.
    """
    metadata = row.get("metadata")
    refs = metadata.get("quote_refs") if isinstance(metadata, dict) else None
    if not isinstance(refs, list):
        return content
    lines: list[str] = []
    for ref in refs:
        if not isinstance(ref, dict) or not str(ref.get("text") or "").strip():
            continue
        text = neutralize_system_brackets(str(ref["text"]).strip())
        source = neutralize_system_brackets(str(ref.get("source") or "").strip())
        line = f"[{ref.get('n')}] «{text}»"
        lines.append(f"{line}\n— {source}" if source else line)
    return "\n\n".join([content, *lines]) if lines else content


def append_next_steps_note(content: str, row: dict) -> str:
    """Return ``content`` with the turn's system notes appended, if any.

    Order mirrors the bubble: the follow-up question note
    (:func:`build_follow_up_note`, from ``metadata.follow_up_question``) first,
    then the «أسئلة المتابعة» note (:func:`build_follow_up_questions_note`),
    then the chips note (:func:`build_next_steps_note`). A row with none of these
    fields is returned unchanged (every row written before the unified
    responder).
    """
    notes = [
        n
        for n in (
            build_follow_up_note(_row_follow_up_question(row)),
            build_follow_up_questions_note(_row_follow_up_questions(row)),
            build_next_steps_note(_row_next_steps(row)),
        )
        if n
    ]
    return "\n".join([content, *notes]) if notes else content


def compose_bubble(
    chat_summary_md: str | None,
    key_findings: list[str] | None = None,
    follow_up_question: str | None = None,
) -> str:
    """Assemble the final chat bubble text (plan ``unified_responder.md`` §6.2).

    ``chat_summary_md`` → (writing turns: ``key_findings`` as bullets) → the
    follow-up question as its OWN paragraph, always last. The closing line
    («والتفاصيل والمراجع الكاملة في بطاقة البحث المرفقة.») stays the last line
    of ``chat_summary_md``; the question is never merged into it. Empty parts
    are skipped, so a turn with no question and no findings is just the summary.

    Bullets use «•» — the same marker the orchestrator streams for
    ``key_findings`` today (``orchestrator.py`` ``"\\n".join(f"• {k}" …)``).
    """
    parts: list[str] = []
    summary = (chat_summary_md or "").strip()
    if summary:
        parts.append(summary)
    bullets = [f"• {str(k).strip()}" for k in (key_findings or []) if str(k or "").strip()]
    if bullets:
        parts.append("\n".join(bullets))
    question = (follow_up_question or "").strip()
    if question:
        parts.append(question)
    return "\n\n".join(parts)


def messages_to_history(
    rows: list[dict],
    wi_provenance: dict[str, tuple[int | None, str, str]] | None = None,
) -> list[ModelMessage]:
    """
    Convert rows from the `messages` table into Pydantic AI message history.

    Each row must have at least `role` and `content` keys.
    - role="user"      → ModelRequest with UserPromptPart
    - role="assistant"  → ModelResponse with TextPart
    - role="system"     → ModelRequest with UserPromptPart (treated as context)

    Rows are expected to be ordered by created_at ASC.

    ``wi_provenance`` (optional) maps ``item_id`` → ``(wi_seq, kind, title)``.
    When provided, an assistant row carrying ``artifact_ids`` gets a one-line
    provenance tag prepended to its text (which agent produced the turn + which
    ``WI-{seq}`` + its title). This is the signal the router needs to recognise a
    follow-up that refines the just-produced artifact. When omitted, behaviour
    is identical to before (plain text, no tags) — only the router opts in.

    User rows may additionally carry ``attached_wi_ids`` (workspace item ids
    the user attached to that message, loaded from ``message_attachments`` by
    the caller). With ``wi_provenance`` present those turns get the
    :func:`build_user_attachment_tag` marker prepended, so agents can tell
    which uploaded file / attached blog belongs to which user message.

    Assistant rows carrying ``metadata.next_steps`` get the
    :func:`build_next_steps_note` line appended (the chips offered under that
    reply), so a typed «نعم» after an offer stays resolvable. Callers must
    select ``metadata`` for this to fire.

    ``agent_question`` rows get the :func:`build_pause_question_tag` marker
    prepended, so the router can tell a specialist's question from its own
    reply. ``agent_answer`` rows are ordinary user turns. The router's reply
    after a planner hand-back gets :data:`HANDBACK_TAG`. The responder runs on
    this same list, so ``responder/context.py::HISTORY_LEGEND`` explains both
    markers too.

    Identifier masking (وضع السرية): the router's prior-turn history comes
    through here (via ``load_router_context``), NOT through the orchestrator's
    ``_load_recent_messages``. Each fully-assembled message (the provenance tag
    + the body, WI titles included) is passed through the turn's active codec so
    the router LLM never sees raw prior-turn PII. Byte-identical passthrough when
    masking is disabled or no turn codec is active (tests, non-LLM callers). New
    fakes minted here are persisted by the caller (``_route``) BEFORE the router
    LLM consumes them; this function is pure w.r.t. the DB, so it never persists.
    """
    from backend.app.services.masking_service import active_codec

    codec = active_codec()

    def _enc(text: str) -> str:
        # Encode one assembled surface. Resilient: a codec hiccup degrades to
        # the raw text rather than dropping the row from history.
        if codec is None or not text:
            return text
        try:
            return codec.encode(text)
        except Exception:  # noqa: BLE001
            return text

    history: list[ModelMessage] = []
    for row in rows:
        role = row.get("role", "")
        content = row.get("content", "")
        if not content:
            continue
        content = neutralize_system_brackets(content)

        if role == "user":
            text = content
            if wi_provenance:
                attached_ids = row.get("attached_wi_ids") or []
                if attached_ids:
                    tag = build_user_attachment_tag(list(attached_ids), wi_provenance)
                    if tag:
                        text = f"{tag}\n{content}"
            history.append(ModelRequest(parts=[UserPromptPart(content=_enc(text))]))
        elif role == "assistant":
            text = content
            if wi_provenance:
                artifact_ids = provenance_item_ids(row)
                if artifact_ids:
                    tag = build_provenance_tag(artifact_ids, wi_provenance)
                    if tag:
                        text = f"{tag}\n{content}"
            pause_tag = build_pause_question_tag(row)
            if pause_tag:
                text = f"{pause_tag}\n{text}"
            handback_tag = build_handback_tag(row)
            if handback_tag:
                text = f"{handback_tag}\n{text}"
            text = append_quote_refs(text, row)
            # Chips offered under this turn (metadata.next_steps) — independent
            # of wi_provenance; encoded with the rest of the surface below.
            text = append_next_steps_note(text, row)
            history.append(ModelResponse(parts=[TextPart(content=_enc(text))]))
        elif role == "system":
            # System-injected messages (e.g. task summaries) appear as assistant context
            history.append(ModelResponse(parts=[TextPart(content=_enc(content))]))

    return history
