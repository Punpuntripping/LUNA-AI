"""Runner of the search assessor (.claude/plans/search_assessor_threads.md §4).

Two entry points, both background tasks that **never raise and never delay the
reply**:

- :func:`schedule_search_assessment` — called by the deep-search publisher the
  moment a report is published (``agent_search.publisher``): an ordinary search,
  or one search inside a «بحث شامل» — no difference (D15).
- :func:`schedule_merge_assessment` — called by «بحث شامل» after its merged item is
  published (``extended.wiring``). It waits for EVERY search assessment of the run
  (D17) up to :data:`MERGE_WAIT_S`; if one is missing or failed, no merge
  assessment (Q6 default) and the searches' scores stand.

Like ``convo_memory_writer``:

* **Own task, own ledger scope** (``collect_llm_calls``) stamped with the turn's
  ``message_id``: billed to the user (D18), even after the turn's scope flushed.
* **The context is copied at task creation**, so the turn's masking codec still
  encodes / decodes after the turn reset its own. Inputs from the pipeline arrive
  ENCODED; DB text is encoded here; the model's output is decoded before storing.
* **A failed run keeps what its finished requests cost** (``track_stage`` with a
  ``RunUsage`` that outlives the exception).
* **Writes are serialized per conversation** (an in-process lock): two searches of
  one «بحث شامل» can finish together; their models run side by side, their thread
  rows are written one after the other.

Off for a user (``SEARCH_ASSESSOR_ENABLED`` / ``_USERS``) → nothing is scheduled,
no read, no call.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
import weakref
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Mapping, Optional, Sequence

from pydantic_ai.usage import RunUsage

from agents.utils.search_assessor_flags import search_assessor_enabled
from agents.utils.tracking import track_stage
from agents.utils.usage_sink import collect_llm_calls
from shared.observability import get_logfire

from .agent import ASSESSOR_LIMITS, SLOT, clean, create_search_assessor
from .models import (
    AssessorInput,
    AssessorOutput,
    AssessorResult,
    FollowUpQuestion,
    OpenQuestion,
    SearchAssessment,
    ThreadCard,
)
from .prompts import PROMPT_VERSION, build_user_message
from .store import (
    answer_text,
    apply_thread_scores,
    close_questions,
    insert_questions,
    load_conversation_questions,
    load_reply,
    mark_questions_merged,
    note_questions_on_message,
    park_questions,
    reply_saved_late,
    user_moved_on,
    write_assessment,
)
from .threads import load_threads

logger = logging.getLogger(__name__)
_logfire = get_logfire()

#: One whole run (its retries included).
SEARCH_RUN_TIMEOUT_S = 420.0
MERGE_RUN_TIMEOUT_S = 540.0
#: How long merge mode waits for the searches' assessments (D17). They normally end
#: minutes before the merger; the ceiling only guards a hung call (a stalled model
#: call has outlived ``wait_for`` before — angle map, 2026-11-23).
MERGE_WAIT_S = 600.0

_BACKGROUND_TASKS: set[asyncio.Task] = set()
#: item_id → its search-assessment task (merge mode waits on these, or reads the
#: result of a finished one). In-process only; insertion order = age.
_SEARCH_TASKS: dict[str, asyncio.Task] = {}
_MAX_REMEMBERED = 500
_WRITE_LOCKS: dict[str, asyncio.Lock] = {}


# --------------------------------------------------------------------------- codec


def _encode(text: str) -> str:
    from backend.app.services.masking_service import encode_active

    return encode_active(text or "") if text else ""


def _decode(text: str) -> str:
    from backend.app.services.masking_service import decode_for_persist

    return decode_for_persist(text or "") if text else ""


def _persist_mappings(supabase: Any, user_id: str) -> None:
    try:
        from backend.app.services.masking_service import active_codec, persist_new_mappings

        persist_new_mappings(supabase, user_id, active_codec())
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: mappings not persisted (%s)", type(exc).__name__)


def _encoded_card(card: ThreadCard) -> ThreadCard:
    return ThreadCard(
        id=card.id, map_id=card.map_id, seq=card.seq, title=_encode(card.title), kind=card.kind,
        side=_encode(card.side), argument=_encode(card.argument),
        legal_question=_encode(card.legal_question), weakness=_encode(card.weakness),
        ocr_suspect=card.ocr_suspect, score=card.score, lean=card.lean, left_out=_encode(card.left_out),
    )


def _decoded_output(out: AssessorOutput) -> AssessorOutput:
    """The output with every text field decoded (store-real invariant)."""
    def point(p: Any) -> Any:
        return p.model_copy(update={k: _decode(getattr(p, k)) for k in ("finding", "missing", "search_hint")})

    return AssessorOutput(
        request=point(out.request),
        threads=[point(t) for t in out.threads],
        questions=[
            q.model_copy(update={
                "text": _decode(q.text),
                "why_open": _decode(q.why_open),
                "document": _decode(q.document),
                "options": [
                    o.model_copy(update={"label": _decode(o.label), "description": _decode(o.description)})
                    for o in q.options
                ],
            })
            for q in out.questions
        ],
        closed_questions=list(out.closed_questions),
        dropped_questions=[d.model_copy(update={"text": _decode(d.text)}) for d in out.dropped_questions],
    )


# --------------------------------------------------------------------------- input


def _memory_md(supabase: Any, conversation_id: str, user_id: str) -> str:
    from agents.utils.conversation_memory import encode_entries, load_conversation_memory, render_conversation_memory

    entries = load_conversation_memory(supabase, conversation_id, user_id)
    return render_conversation_memory(encode_entries(entries)) or ""


async def _context(inp: AssessorInput, supabase: Any) -> tuple[AssessorInput, list[ThreadCard]]:
    """Fill threads, file summaries, memory and the questions already put to the user
    (encoded). Returns the input and the REAL thread cards (the row writes use their
    real titles). A «بحث شامل»'s own searches have no question rows (their questions
    are the merge's input), so nothing needs excluding."""
    cards, attachments = await asyncio.to_thread(load_threads, supabase, inp.conversation_id, inp.user_id)
    asked = await asyncio.to_thread(load_conversation_questions, supabase, inp.conversation_id, inp.user_id)
    memory_md = await asyncio.to_thread(_memory_md, supabase, inp.conversation_id, inp.user_id)
    inp.threads = [_encoded_card(c) for c in cards]
    inp.file_summaries = [
        (_encode(str(a.get("title") or "")), _encode(str(a.get("summary") or "")))
        for a in attachments if str(a.get("summary") or "").strip()
    ]
    inp.open_questions = [
        OpenQuestion(
            label=f"Q{n}",
            question_id=str(row.get("question_id") or ""),
            text=_encode(str(row.get("text") or "")),
            status=str(row.get("status") or "open"),
            answer=_encode(answer_text(row.get("answer"))),
        )
        for n, row in enumerate([r for r in asked if r.get("question_id") and r.get("text")], start=1)
    ]
    inp.memory_md = memory_md
    _persist_mappings(supabase, inp.user_id)
    return inp, cards


# --------------------------------------------------------------------------- library check

#: Words that may stand around a law's title when a question asks for the text itself:
#: «نص المادة 77 من …», «الباب السادس من …» (folded: ة → ه, أ → ا). Any other word
#: makes the paper the user's own: «وثيقة التأمين الصحي», «قرار الفصل الصادر وفق …».
_TEXT_OF_WORDS = frozenset(
    "و من في نص نصوص النص نسخه صوره كامل كامله الكامل الماده ماده المادتان المادتين المواد مواد "
    "البند الفقره الباب الفصل القسم الجزء رقم".split()
)


def _library_titles(supabase: Any) -> Any:
    """The library's title index (cached per process). Sync."""
    from agents.completion_search.lookups import load_title_index

    return load_title_index(supabase)


def library_title_id(document: str, titles: Any) -> Optional[str]:
    """The regulation id when ``document`` names a library title as a whole and asks for
    nothing but its text, else ``None``. Pure: the completion search's citation scan, no
    model. A title inside the name of the user's own paper does not count."""
    from agents.tool_repository.citation_scan import KIND_NAMED, _ord_class, fold, scan_citations

    scan = scan_citations(document or "", None, titles)
    laws = [
        law for law in scan.laws
        if law.kind == KIND_NAMED and law.in_library and not law.open_end and not law.exec_of
    ]
    if not laws:
        return None
    spans = sorted(
        [(law.char_start, law.char_end) for law in scan.laws]
        + [(m.char_start, m.char_end) for m in scan.mentions]
    )
    rest: list[str] = []
    pos = 0
    for start, end in spans:
        if start > pos:
            rest.append(document[pos:start])
        pos = max(pos, end)
    rest.append(document[pos:])
    for word in fold(" ".join(rest)).split():
        word = word.strip("()[]{}«»\"'،,.:؛;-–—/\\")
        if word and word not in _TEXT_OF_WORDS and not word.isdigit() and _ord_class(word) is None:
            return None
    ids = titles.ids(laws[0].key)
    return ids[0] if ids else None


async def _drop_documents_in_library(inp: AssessorInput, out: AssessorOutput, supabase: Any) -> AssessorOutput:
    """A `document` question asking for a text our library holds is dropped (the prompt
    already forbids asking for official texts; this is the safety net). No match keeps
    the question as it is. Never raises: a failed lookup keeps every question."""
    if not any(q.kind == "document" and q.document.strip() for q in out.questions):
        return out

    def found() -> list[Optional[str]]:
        titles = _library_titles(supabase)
        return [
            library_title_id(_decode(q.document), titles) if q.kind == "document" and q.document.strip() else None
            for q in out.questions
        ]

    try:
        reg_ids = await asyncio.to_thread(found)
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: library check failed, questions kept (%s)", type(exc).__name__)
        return out
    kept: list[FollowUpQuestion] = []
    for q, reg_id in zip(out.questions, reg_ids):
        if reg_id:
            _logfire.info(
                "search_assessor.document_in_library",
                item_id=inp.item_id, conversation_id=inp.conversation_id, reg_id=reg_id,
            )
            continue
        kept.append(q)
    if len(kept) == len(out.questions):
        return out
    return out.model_copy(update={"questions": kept})


# --------------------------------------------------------------------------- run


def _record_run(span: Any, result: Any) -> None:
    try:
        span.record_run(result, slot=SLOT)
    except Exception as exc:  # noqa: BLE001
        logger.debug("search_assessor: record_run failed: %s", type(exc).__name__)


async def _assess(inp: AssessorInput, timeout_s: float) -> AssessorOutput:
    """One bounded model run. Raises; :func:`_run` catches it."""
    agent = create_search_assessor()
    prompt = build_user_message(inp)
    spent = RunUsage()
    with track_stage(
        f"search_assessor.{inp.mode}",
        conversation_id=inp.conversation_id,
        case_id=inp.case_id,
        agent_family="memory",
        item_id=inp.item_id,
        mode=inp.mode,
        threads=len(inp.threads),
        prompt_chars=len(prompt),
    ) as span:
        try:
            result = await asyncio.wait_for(
                agent.run(prompt, deps=inp, usage_limits=ASSESSOR_LIMITS, usage=spent),
                timeout=timeout_s,
            )
        except (Exception, asyncio.CancelledError):
            _record_run(span, SimpleNamespace(usage=lambda: spent))
            raise
        _record_run(span, result)
    return result.output


def _question_rows(questions: Sequence[FollowUpQuestion]) -> list[dict]:
    """The assessment row's raw copy (review + merge input)."""
    return [{**q.model_dump(), "status": "open"} for q in questions]


def _conversation_question_rows(inp: AssessorInput, questions: Sequence[FollowUpQuestion]) -> list[dict]:
    """``conversation_questions`` rows (REAL text) for the questions put to the user.
    ``created_at`` is set here so the live event sorts like GET (contract sort)."""
    created_at = datetime.now(timezone.utc).isoformat()
    return [
        {
            "question_id": str(uuid.uuid4()),
            "conversation_id": inp.conversation_id,
            "user_id": inp.user_id,
            "message_id": inp.message_id,
            "assessment_item_id": inp.item_id,
            "text": q.text,
            "why_open": q.why_open,
            "kind": q.kind,
            "priority": q.priority,
            "thread": q.thread,
            "options": [o.model_dump() for o in q.options],
            "document": q.document,
            "seq": n,
            "status": "open",
            "created_at": created_at,
        }
        for n, q in enumerate(questions, start=1)
    ]


async def _store(
    inp: AssessorInput,
    out: AssessorOutput,
    cards: Sequence[ThreadCard],
    supabase: Any,
    *,
    model_ms: int,
    source_items: Sequence[str] = (),
) -> tuple[bool, int, list[dict]]:
    """Decode, write the assessment row, the thread rows, close the questions this
    run answered, and write the questions put to the user.
    ``(stored, threads_written, question_rows)``."""
    real = _decoded_output(out)
    row = {
        "item_id": inp.item_id,
        "conversation_id": inp.conversation_id,
        "user_id": inp.user_id,
        "mode": inp.mode,
        "source_items": list(source_items),
        "prompt_version": PROMPT_VERSION,
        "model": SLOT,
        "request": real.request.model_dump(),
        "threads": [t.model_dump() for t in real.threads],
        "questions": _question_rows(real.questions),
        "dropped_questions": [d.model_dump() for d in real.dropped_questions],
        "duration_ms": model_ms,
    }
    lock = _WRITE_LOCKS.setdefault(inp.conversation_id, asyncio.Lock())
    async with lock:
        stored = await asyncio.to_thread(write_assessment, supabase, row)
        if not stored:
            return False, 0, []
        written = await asyncio.to_thread(
            lambda: apply_thread_scores(
                supabase,
                conversation_id=inp.conversation_id,
                user_id=inp.user_id,
                cards=cards,
                entries=real.threads,
                source="assessor_merge" if inp.mode == "merge" else "assessor",
                item_id=inp.item_id,
            )
        )
        if inp.mode == "merge" and source_items:
            await asyncio.to_thread(lambda: mark_questions_merged(supabase, source_items, user_id=inp.user_id))
        ids = {q.label: q.question_id for q in inp.open_questions}
        closing = [ids[label] for label in real.closed_questions if ids.get(label)]
        if closing:
            await asyncio.to_thread(
                lambda: close_questions(
                    supabase, closing, user_id=inp.user_id, conversation_id=inp.conversation_id,
                    closed_by=f"{inp.mode}:{inp.item_id}",
                )
            )
        question_rows: list[dict] = []
        if inp.shown and real.questions:
            rows = _conversation_question_rows(inp, real.questions)
            if await asyncio.to_thread(insert_questions, supabase, rows):
                # The reply's metadata names them: message_service from the event
                # (normal path), or _finish_late (late path) — never from here.
                question_rows = rows
    return True, written, question_rows


async def _run(
    inp: AssessorInput,
    supabase: Any,
    *,
    cards: Sequence[ThreadCard],
    timeout_s: float,
    source_items: Sequence[str] = (),
    item_id_ready: Optional[Callable[[], Awaitable[Optional[str]]]] = None,
) -> AssessorResult:
    """Run, clean, store. Never raises. ``item_id_ready`` (the beside-the-responder
    path): the model runs before its report is published; the store waits for the
    report's item id — ``None`` = the report was not published (D35): nothing is
    stored, what the model cost stays billed."""
    started = time.perf_counter()
    result = AssessorResult(ok=False, item_id=inp.item_id, mode=inp.mode)
    try:
        with collect_llm_calls(
            supabase,
            conversation_id=inp.conversation_id,
            user_id=inp.user_id,
            message_id=inp.message_id,
            case_id=inp.case_id,
        ):
            raw = await _assess(inp, timeout_s)
        out = clean(inp, raw)
        model_ms = int((time.perf_counter() - started) * 1000)
        out = await _drop_documents_in_library(inp, out, supabase)
        if item_id_ready is not None:
            item_id = await item_id_ready()
            if not item_id:
                result = AssessorResult(ok=False, item_id="", mode=inp.mode, output=out, error="not_published")
                _logfire.info("search_assessor.dropped", conversation_id=inp.conversation_id, why="not_published")
                return result
            inp.item_id = item_id
            result = AssessorResult(ok=False, item_id=item_id, mode=inp.mode)
        stored, written, question_rows = await _store(
            inp, out, cards, supabase, model_ms=model_ms, source_items=source_items,
        )
        result = AssessorResult(
            ok=stored, item_id=inp.item_id, mode=inp.mode, output=out,
            threads_written=written, question_rows=question_rows, error="" if stored else "store_failed",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "search_assessor %s failed: item_id=%s error=%s", inp.mode, inp.item_id, type(exc).__name__,
        )
        result = AssessorResult(ok=False, item_id=inp.item_id, mode=inp.mode, error=type(exc).__name__)
    _logfire.info(
        "search_assessor.done",
        mode=inp.mode,
        item_id=inp.item_id,
        conversation_id=inp.conversation_id,
        ok=result.ok,
        error=result.error,
        threads=len(inp.threads),
        threads_scored=len(result.output.threads) if result.output else 0,
        threads_written=result.threads_written,
        questions=len(result.output.questions) if result.output else 0,
        questions_shown=len(result.question_rows),
        questions_closed=len(result.output.closed_questions) if result.output else 0,
        duration_s=round(time.perf_counter() - started, 2),
    )
    return result


# --------------------------------------------------------------------------- search mode


async def run_search_assessment(inp: AssessorInput, supabase: Any) -> AssessorResult:
    """Assess one report (``inp.mode == "search"``; request/report/gaps encoded). Never raises."""
    try:
        inp, cards = await _context(inp, supabase)
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: context failed for %s (%s)", inp.item_id, type(exc).__name__)
        return AssessorResult(ok=False, item_id=inp.item_id, mode="search", error=type(exc).__name__)
    return await _run(inp, supabase, cards=cards, timeout_s=SEARCH_RUN_TIMEOUT_S)


def _keep(task: asyncio.Task) -> None:
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


def schedule_search_assessment(
    *,
    supabase: Any,
    user_id: str,
    conversation_id: str,
    item_id: str,
    request: str,
    report: str,
    report_title: str = "",
    gaps: Sequence[str] = (),
    message_id: Optional[str] = None,
    case_id: Optional[str] = None,
    shown: bool = True,
) -> Optional[asyncio.Task]:
    """Start the assessment of a just-published report. ``request`` / ``report`` /
    ``gaps`` are pipeline text (ENCODED). ``shown`` — False for a search inside a
    «بحث شامل» (its questions feed the merge, never the user). ``None`` when off for
    the user or the task could not be created. Never raises."""
    try:
        if not item_id or not conversation_id or not search_assessor_enabled(user_id):
            return None
        inp = AssessorInput(
            mode="search",
            conversation_id=str(conversation_id),
            user_id=str(user_id),
            item_id=str(item_id),
            request=request or "",
            report=report or "",
            report_title=report_title or "",
            gaps=[g for g in gaps or [] if str(g or "").strip()],
            message_id=message_id,
            case_id=case_id,
            shown=shown,
        )
        task = asyncio.get_running_loop().create_task(
            run_search_assessment(inp, supabase), name="search_assessor.search",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: not started (%s)", type(exc).__name__)
        return None
    _remember(str(item_id), task)
    _keep(task)
    return task


# --------------------------------------------------------------------------- beside the responder

#: D22 — the reply waits for its questions at most this long after the responder
#: (or the «بحث شامل» chat summary) finished; past it the reply goes out with
#: ``follow_up_questions_pending`` and the client polls.
FOLLOW_UP_CEILING_S = 45.0
#: A beside assessment whose report is never bound (a caller that crashed between
#: the responder and the publish) gives up after this long.
_BIND_TIMEOUT_S = 900.0
#: The late path: how long the questions wait for the reply's own last save
#: (message_service writes ``follow_up_questions_pending`` at ``done``) before
#: naming themselves on it anyway (a reply whose stream died never saves).
LATE_NOTE_WAIT_S = 180.0
_LATE_NOTE_POLL_S = 2.0

#: Assessments whose questions go under a reply → where to name them if the
#: reply goes out first. Weak: an assessment nobody waits for just drops out.
_LATE_NOTES: "weakref.WeakKeyDictionary[asyncio.Task, dict]" = weakref.WeakKeyDictionary()


def _expect_reply(task: asyncio.Task, inp: AssessorInput, supabase: Any) -> None:
    if inp.shown and inp.message_id:
        _LATE_NOTES[task] = {
            "supabase": supabase,
            "message_id": str(inp.message_id),
            "conversation_id": inp.conversation_id,
            "user_id": inp.user_id,
        }


async def _finish_late(
    task: asyncio.Task, supabase: Any, *, message_id: str, conversation_id: str, user_id: str,
) -> None:
    """The late path (§15.4 c): the reply went out with
    ``follow_up_questions_pending``. Once the assessment ended AND the reply's own
    last save is in, name its questions on the reply and clear the flag (with or
    without questions), so the two read-merge-writes of ``messages.metadata``
    never cross. Questions the user already moved past (a newer user message —
    sent while they were still coming) land ``pending``, not ``open`` (D28).
    Never raises."""
    try:
        await asyncio.wait({task})
        res = task.result() if not task.cancelled() and task.exception() is None else None
        rows = list(res.question_rows) if isinstance(res, AssessorResult) else []
        deadline = time.monotonic() + LATE_NOTE_WAIT_S
        while True:
            reply = await asyncio.to_thread(
                load_reply, supabase, message_id=message_id, conversation_id=conversation_id,
            )
            if reply_saved_late(reply) or time.monotonic() >= deadline:
                break
            await asyncio.sleep(_LATE_NOTE_POLL_S)
        after = str((reply or {}).get("created_at") or "")
        if rows and await asyncio.to_thread(
            user_moved_on, supabase, conversation_id=conversation_id, after=after,
        ):
            await asyncio.to_thread(
                park_questions, supabase, [r.get("question_id") for r in rows],
                user_id=user_id, conversation_id=conversation_id,
            )
        await asyncio.to_thread(
            note_questions_on_message, supabase, message_id, rows, conversation_id=conversation_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: late questions not finished (%s)", type(exc).__name__)


async def wait_for_questions(
    task: Optional[asyncio.Task], *, since: Optional[float] = None, ceiling_s: float = FOLLOW_UP_CEILING_S,
) -> Optional[list[dict]]:
    """The questions a running assessment put to the user, waiting until
    ``since + ceiling_s`` (``time.monotonic()``; ``None`` = now). ``None`` = not ready
    in time (the late path); ``[]`` = none (no task, failed, nothing kept). Never
    raises; never cancels the task — a late one still stores its rows."""
    if task is None:
        return []
    remaining = max(0.0, (since if since is not None else time.monotonic()) + ceiling_s - time.monotonic())
    try:
        done, _ = await asyncio.wait({task}, timeout=remaining)
    except Exception:  # noqa: BLE001
        return []
    late = _LATE_NOTES.pop(task, None)
    if not done:
        if late is not None:
            _keep(asyncio.get_running_loop().create_task(
                _finish_late(task, **late), name="search_assessor.late_note",
            ))
        return None
    if task.cancelled() or task.exception() is not None:
        return []
    res = task.result()
    return list(res.question_rows) if isinstance(res, AssessorResult) else []


class BesideAssessment:
    """An ordinary deep search's assessment, started the moment the aggregator's
    report is ready — beside the responder (§15.4 b, D21). The model runs at once;
    the rows wait for :meth:`bind` (the published report's item id) or :meth:`drop`
    (not published, D35). The caller waits with :meth:`questions`."""

    def __init__(self, inp: AssessorInput, supabase: Any) -> None:
        loop = asyncio.get_running_loop()
        self.inp = inp
        self.supabase = supabase
        self.reply_ready_at: Optional[float] = None
        self._item_id: asyncio.Future = loop.create_future()
        self.task: asyncio.Task = loop.create_task(self._run(), name="search_assessor.beside")
        _keep(self.task)
        _expect_reply(self.task, inp, supabase)

    def mark_reply_ready(self) -> None:
        """The responder finished: the ceiling counts from now."""
        if self.reply_ready_at is None:
            self.reply_ready_at = time.monotonic()

    def bind(self, *, item_id: str) -> None:
        if item_id and not self._item_id.done():
            self._item_id.set_result(str(item_id))

    def drop(self) -> None:
        if not self._item_id.done():
            self._item_id.set_result(None)

    async def questions(self, ceiling_s: float = FOLLOW_UP_CEILING_S) -> Optional[list[dict]]:
        return await wait_for_questions(self.task, since=self.reply_ready_at, ceiling_s=ceiling_s)

    async def _bound_item_id(self) -> Optional[str]:
        try:
            return await asyncio.wait_for(asyncio.shield(self._item_id), timeout=_BIND_TIMEOUT_S)
        except Exception:  # noqa: BLE001
            return None

    async def _run(self) -> AssessorResult:
        try:
            inp, cards = await _context(self.inp, self.supabase)
        except Exception as exc:  # noqa: BLE001
            logger.warning("search_assessor: beside context failed (%s)", type(exc).__name__)
            return AssessorResult(ok=False, item_id="", mode="search", error=type(exc).__name__)
        return await _run(
            inp, self.supabase, cards=cards, timeout_s=SEARCH_RUN_TIMEOUT_S, item_id_ready=self._bound_item_id,
        )


def start_beside_assessment(
    *,
    supabase: Any,
    user_id: str,
    conversation_id: str,
    message_id: str,
    request: str,
    report: str,
    report_title: str = "",
    gaps: Sequence[str] = (),
    case_id: Optional[str] = None,
) -> Optional[BesideAssessment]:
    """Start an ordinary deep search's assessment before its report is published.
    ``request`` / ``report`` / ``gaps`` are pipeline text (ENCODED); ``message_id`` =
    the reply the questions go under. ``None`` when off for the user or not started.
    Never raises."""
    try:
        if not conversation_id or not message_id or not search_assessor_enabled(user_id):
            return None
        inp = AssessorInput(
            mode="search",
            conversation_id=str(conversation_id),
            user_id=str(user_id),
            item_id="",
            request=request or "",
            report=report or "",
            report_title=report_title or "",
            gaps=[g for g in gaps or [] if str(g or "").strip()],
            message_id=str(message_id),
            case_id=case_id,
            shown=True,
        )
        return BesideAssessment(inp, supabase)
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: beside not started (%s)", type(exc).__name__)
        return None


def _remember(item_id: str, task: asyncio.Task) -> None:
    """Keep the task — FINISHED ones too: a search assessment normally ends minutes
    before its «بحث شامل» merger, and the merge reads its result then. Bounded: the
    oldest finished entries go first."""
    _SEARCH_TASKS.pop(item_id, None)
    _SEARCH_TASKS[item_id] = task
    if len(_SEARCH_TASKS) > _MAX_REMEMBERED:
        for key in [k for k, t in _SEARCH_TASKS.items() if t.done()][: len(_SEARCH_TASKS) - _MAX_REMEMBERED]:
            del _SEARCH_TASKS[key]


def pending_search_assessment(item_id: str) -> Optional[asyncio.Task]:
    """The search-assessment task of ``item_id`` (running or just finished), if any."""
    return _SEARCH_TASKS.get(str(item_id))


# --------------------------------------------------------------------------- merge mode


def _thread_id_of(cards: Sequence[ThreadCard], map_id: str) -> dict[str, str]:
    """``{"A3": "T7"}`` — the merger's angle ids (A + seq of the plan's map) → thread ids."""
    return {f"A{c.seq}": c.id for c in cards if c.map_id == map_id}


async def run_merge_assessment(
    inp: AssessorInput,
    supabase: Any,
    *,
    map_id: str,
    merger: Mapping[str, Any],
    searches: Sequence[tuple[str, str, Optional[asyncio.Task]]],
) -> AssessorResult:
    """Wait for every search assessment, then assess the «بحث شامل» as a whole.

    ``searches`` — ``(item_id, title, task)`` per published report, plan order. A
    task that is missing, still running at :data:`MERGE_WAIT_S`, or not ok → no
    merge assessment (D17, Q6). Never raises."""
    item_ids = [s[0] for s in searches]
    tasks = [s[2] for s in searches]
    if not searches or any(t is None for t in tasks):
        return _skip(inp, "search_assessment_missing")
    done, pending = await asyncio.wait(set(tasks), timeout=MERGE_WAIT_S)
    if pending:
        return _skip(inp, "search_assessment_timeout")
    results: list[AssessorResult] = []
    for t in tasks:
        r = t.result() if not t.cancelled() and t.exception() is None else None
        if not isinstance(r, AssessorResult) or not r.ok or r.output is None:
            return _skip(inp, "search_assessment_failed")
        results.append(r)

    try:
        inp, cards = await _context(inp, supabase)
        to_thread = _thread_id_of(cards, map_id)
        mine = [c for c in cards if c.map_id == map_id]
        left_out = {to_thread.get(str(e.get("angle") or "")): str(e.get("why") or "") for e in merger.get("left_out") or []}
        enc = {c.id: c for c in inp.threads}
        inp.threads = []
        for c in mine:
            card = enc[c.id]
            if left_out.get(c.id):
                # Already encoded: the merger's adapter encodes the plan's reasons.
                card.left_out = left_out[c.id]
            inp.threads.append(card)
        inp.merger_scores = [
            {"thread": to_thread[str(s.get("angle"))], "status": s.get("status"), "note": s.get("note") or ""}
            for s in merger.get("angle_status") or []
            if str(s.get("angle") or "") in to_thread
        ]
        inp.settled = [dict(r) for r in merger.get("resolved") or [] if isinstance(r, Mapping)]
        inp.assessments = [
            SearchAssessment(label=f"S{n}", item_id=item_id, title=title, output=r.output)
            for n, ((item_id, title, _), r) in enumerate(zip(searches, results), start=1)
        ]
        _persist_mappings(supabase, inp.user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: merge context failed for %s (%s)", inp.item_id, type(exc).__name__)
        return AssessorResult(ok=False, item_id=inp.item_id, mode="merge", error=type(exc).__name__)
    return await _run(inp, supabase, cards=mine, timeout_s=MERGE_RUN_TIMEOUT_S, source_items=item_ids)


def _skip(inp: AssessorInput, why: str) -> AssessorResult:
    logger.info("search_assessor: merge skipped for %s (%s)", inp.item_id, why)
    _logfire.info("search_assessor.merge_skipped", item_id=inp.item_id, conversation_id=inp.conversation_id, why=why)
    return AssessorResult(ok=False, item_id=inp.item_id, mode="merge", error=why)


def schedule_merge_assessment(
    *,
    supabase: Any,
    user_id: str,
    conversation_id: str,
    merged_item_id: str,
    merged_answer: str,
    merger: Optional[Mapping[str, Any]],
    map_id: str,
    request: str,
    reports: Sequence[tuple[str, str]],
    message_id: Optional[str] = None,
    case_id: Optional[str] = None,
    shown: bool = True,
) -> Optional[asyncio.Task]:
    """Start the merge assessment of a published «بحث شامل». ``shown`` — its
    questions go under the final reply (the «أسئلة المتابعة» sheet on for the
    user); False = stored on the assessment only. ``reports`` —
    ``(item_id, title)`` of each published report, plan order; ``merged_answer`` /
    ``request`` / titles are pipeline text (ENCODED); ``merger`` — the merger's output
    dump (``angle_status``, ``resolved``, ``left_out``). Never raises."""
    try:
        if not merged_item_id or not merger or not search_assessor_enabled(user_id):
            return None
        searches = [(str(i), t or "", pending_search_assessment(str(i))) for i, t in reports if i]
        inp = AssessorInput(
            mode="merge",
            conversation_id=str(conversation_id),
            user_id=str(user_id),
            item_id=str(merged_item_id),
            request=request or "",
            report=merged_answer or "",
            message_id=message_id,
            case_id=case_id,
            shown=shown,
        )
        task = asyncio.get_running_loop().create_task(
            run_merge_assessment(inp, supabase, map_id=str(map_id or ""), merger=dict(merger), searches=searches),
            name="search_assessor.merge",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: merge not started (%s)", type(exc).__name__)
        return None
    _keep(task)
    _expect_reply(task, inp, supabase)
    return task


__all__ = [
    "BesideAssessment",
    "FOLLOW_UP_CEILING_S",
    "MERGE_WAIT_S",
    "start_beside_assessment",
    "wait_for_questions",
    "pending_search_assessment",
    "run_merge_assessment",
    "run_search_assessment",
    "schedule_merge_assessment",
    "schedule_search_assessment",
]
