"""Agent factory + output checks of the search assessor (plan §6.4).

Two layers of checks:

- :func:`problems` — what the model is asked to fix (``ModelRetry``, up to
  :data:`ASSESSOR_RETRIES` times): unknown or repeated thread ids, a merge run
  missing a thread, a score out of range for the mode, a score that disagrees with
  ``missing`` / ``finding``, a ``search`` gap with no ``search_hint``, a question
  with no ``why_open``, a choice question (ocr / fork / priority) with no options, a
  ``document`` question that names no paper, a ``closed_questions`` id that is not
  an open question.
- :func:`clean` — what code fixes without asking, always, on the final output: drop
  unknown / repeated / out-of-range threads, clear a stray ``search_hint`` or
  ``asked_by``, drop a bad ``thread`` on a question, cap ``options`` (none on
  fact / document) and the length of each text, drop questions repeating each
  other or an open one, sort by ``priority`` (highest first), drop تكميلي (D26),
  trim to the mode's ceiling, keep only known ``closed_questions`` ids.

After the last retry the output is accepted and :func:`clean` does the rest — one
stubborn field never costs the whole assessment.
"""
from __future__ import annotations

import logging
import re
from typing import Any

import httpx
from pydantic_ai import Agent, ModelRetry, RunContext, TextOutput
from pydantic_ai.usage import UsageLimits

from agents.utils.agent_models import get_agent_model
from agents.utils.structured_output import make_json_salvager
from agents.utils.today import today_line
from agents.utils.usage_limits import OUTPUT_TOKENS_CAP

from .models import (
    AssessorInput,
    AssessorOutput,
    CHOICE_KINDS,
    Choice,
    FollowUpQuestion,
    MAX_DOCUMENT_QUESTIONS,
    MAX_OPTIONS,
    MIN_PRIORITY_KEPT,
    NO_CHOICE_KINDS,
    REQUEST_ID,
)
from .prompts import SYSTEM_PROMPT

logger = logging.getLogger(__name__)

SLOT = "search_assessor"

#: Set as ``output_retries`` (no tools: from pydantic-ai v2 ``retries`` stops
#: reaching the output validator).
ASSESSOR_RETRIES = 2
ASSESSOR_LIMITS = UsageLimits(output_tokens_limit=OUTPUT_TOKENS_CAP, request_limit=ASSESSOR_RETRIES + 1)

#: One model request on each provider of the chain. A report of ~15k chars with
#: reasoning takes well under this; a stalled head then moves to the fallback.
ASSESSOR_REQUEST_TIMEOUT_S = 180.0
_CONNECT_TIMEOUT_S = 5.0

_RETRY_MSG = (
    "Reply through the output schema only (request, threads, questions, "
    "closed_questions, dropped_questions), with no text outside it."
)


def _chain_with_one_attempt_per_provider() -> Any:
    """The slot's chain with the OpenAI client's own retries off, so a stalled head
    moves to the next provider instead of being retried twice (the
    ``convo_memory_writer`` pattern). ``get_agent_model`` builds new cells per call."""
    model = get_agent_model(SLOT)
    for cell in getattr(model, "models", ()):
        client = getattr(cell, "client", None)
        if client is not None:
            client.max_retries = 0
    return model


def _norm(text: str) -> str:
    """For comparing questions: no diacritics, punctuation or extra spaces."""
    text = re.sub(r"[ً-ْـ]", "", text or "")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def _min_score(inp: AssessorInput) -> int:
    return 1 if inp.mode == "merge" else 2


def problems(inp: AssessorInput, out: AssessorOutput) -> list[str]:
    """What the model is asked to fix. Empty = fine."""
    known = set(inp.thread_ids)
    found: list[str] = []
    seen: set[str] = set()
    floor = _min_score(inp)

    if out.request.score < 2:
        found.append("`request.score` is 2–5: the request was searched.")
    for t in out.threads:
        if t.thread not in known:
            found.append(f"`{t.thread}` is not a thread id; use only {', '.join(inp.thread_ids) or 'none'}.")
        elif t.thread in seen:
            found.append(f"`{t.thread}` appears twice in `threads`; give each thread once.")
        seen.add(t.thread)
        if t.score < floor:
            found.append(f"`{t.thread}`: score 1 is for a thread no search dealt with — leave it out of `threads`.")
    if inp.mode == "merge":
        missing_ids = [i for i in inp.thread_ids if i not in seen]
        if missing_ids:
            found.append(f"Merge mode assesses every thread; missing: {', '.join(missing_ids)}.")

    points = [("request", out.request)] + [(t.thread, t) for t in out.threads if t.thread in known]
    for name, p in points:
        if p.score == 5 and p.missing.strip():
            found.append(f"`{name}`: score 5 means nothing is missing — empty `missing`, or lower the score.")
        if p.score < 5 and not p.missing.strip():
            found.append(f"`{name}`: below 5, `missing` names what keeps it from 5.")
        if p.score >= 3 and not p.finding.strip():
            found.append(f"`{name}`: at score {p.score}, `finding` says what was established.")
        if p.closes_with == "search" and not p.search_hint.strip():
            found.append(f"`{name}`: `closes_with` = search needs a `search_hint`.")

    for n, q in enumerate(out.questions, start=1):
        if not q.why_open.strip():
            found.append(
                f"question {n}: `why_open` says why the request, the report, the memory and the files "
                "do not already answer it — if they do, drop the question."
            )
        if q.kind in CHOICE_KINDS and len(_options(q.options)) < 2:
            found.append(f"question {n}: a `{q.kind}` question carries 2–{MAX_OPTIONS} `options`; with no natural choices it is a `fact`.")
        if q.kind == "document" and not q.document.strip():
            found.append(f"question {n}: a `document` question names the paper in `document`.")
    closable = _closable(inp)
    for label in out.closed_questions:
        if label not in closable:
            found.append(
                f"`{label}` in `closed_questions` is not an open question id; use only {', '.join(sorted(closable)) or 'none'}."
            )
    return found


def _closable(inp: AssessorInput) -> set[str]:
    return {q.label for q in inp.open_questions if q.status in ("open", "pending")}


#: Length caps on what the user sees (and sends back: a choice label travels as
#: ``question_answers[].choice``, ≤ 300 on the backend). Generous — a question
#: or a choice this long is already a broken one.
LABEL_MAX = 120
DESCRIPTION_MAX = 300
QUESTION_MAX = 500
DOCUMENT_MAX = 200
#: Not shown to the user, but stored: a model loop once wrote 12,798 characters here.
WHY_OPEN_MAX = 500


def _clip(text: str, limit: int) -> str:
    """``text`` stripped, cut to ``limit`` at a word boundary when one is near."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit * 0.6:
        cut = cut[:space]
    return cut.rstrip() + "…"


def _options(options: list[Choice]) -> list[Choice]:
    """Choices with a label, each label once, at most :data:`MAX_OPTIONS`."""
    out: list[Choice] = []
    seen: set[str] = set()
    for o in options:
        key = _norm(o.label)
        if key and key not in seen:
            seen.add(key)
            out.append(o.model_copy(update={
                "label": _clip(o.label, LABEL_MAX), "description": _clip(o.description, DESCRIPTION_MAX),
            }))
    return out[:MAX_OPTIONS]


def clean(inp: AssessorInput, out: AssessorOutput) -> AssessorOutput:
    """The final output, fixed by code (see the module docstring). Never raises."""
    known = set(inp.thread_ids)
    floor = _min_score(inp)
    labels = set(inp.search_labels)

    request = out.request.model_copy(update={"score": max(2, out.request.score)})
    if request.closes_with != "search":
        request = request.model_copy(update={"search_hint": ""})

    threads = []
    seen: set[str] = set()
    for t in out.threads:
        if t.thread not in known or t.thread in seen or t.score < floor:
            continue
        seen.add(t.thread)
        if t.closes_with != "search":
            t = t.model_copy(update={"search_hint": ""})
        threads.append(t)

    open_norms = {_norm(q.text) for q in inp.open_questions}
    questions = []
    asked: set[str] = set()
    for q in out.questions:
        key = _norm(q.text)
        if not key or key in asked or key in open_norms:
            continue
        asked.add(key)
        thread = q.thread if q.thread in known or q.thread == REQUEST_ID else None
        options = [] if q.kind in NO_CHOICE_KINDS else _options(q.options)
        if len(options) < 2:
            options = []
        document = _clip(q.document, DOCUMENT_MAX) if q.kind == "document" else ""
        asked_by = [s for s in q.asked_by if s in labels] if inp.mode == "merge" else []
        questions.append(q.model_copy(update={
            "thread": thread, "options": options, "document": document, "asked_by": asked_by,
            "text": _clip(q.text, QUESTION_MAX), "why_open": _clip(q.why_open, WHY_OPEN_MAX),
        }))
    # Highest priority first (stable: the model's order within a level), so the
    # ceiling drops the least important ones; تكميلي is never kept (D26).
    questions.sort(key=lambda q: -q.priority)
    questions = [q for q in questions if q.priority >= MIN_PRIORITY_KEPT]
    documents = 0
    capped: list[FollowUpQuestion] = []
    for q in questions:
        if q.kind == "document":
            documents += 1
            if documents > MAX_DOCUMENT_QUESTIONS:
                continue
        capped.append(q)
    questions = capped[: inp.max_questions]

    closable = _closable(inp)
    closed = list(dict.fromkeys(c for c in out.closed_questions if c in closable))
    dropped = list(out.dropped_questions) if inp.mode == "merge" else []
    return AssessorOutput(
        request=request, threads=threads, questions=questions, closed_questions=closed, dropped_questions=dropped,
    )


def create_search_assessor() -> Agent[AssessorInput, Any]:
    """One agent per run, like the other Layer-4 agents."""
    agent: Agent[AssessorInput, Any] = Agent(
        _chain_with_one_attempt_per_provider(),
        name=SLOT,
        deps_type=AssessorInput,
        output_type=[AssessorOutput, TextOutput(make_json_salvager(AssessorOutput, retry_msg=_RETRY_MSG))],
        instructions=SYSTEM_PROMPT,
        output_retries=ASSESSOR_RETRIES,
        model_settings={"timeout": httpx.Timeout(ASSESSOR_REQUEST_TIMEOUT_S, connect=_CONNECT_TIMEOUT_S)},
    )

    @agent.instructions
    def _today() -> str:
        return today_line()

    @agent.output_validator
    def _check(ctx: RunContext[AssessorInput], output: Any) -> Any:
        if not isinstance(output, AssessorOutput) or ctx.retry >= ASSESSOR_RETRIES:
            return output
        found = problems(ctx.deps, output)
        if found:
            raise ModelRetry("Fix this and return the whole assessment again:\n- " + "\n- ".join(found))
        return output

    return agent


__all__ = [
    "ASSESSOR_LIMITS",
    "ASSESSOR_RETRIES",
    "SLOT",
    "clean",
    "create_search_assessor",
    "problems",
]
