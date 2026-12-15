"""Prompts of the search assessor (.claude/plans/search_assessor_threads.md §5–§6).

One system prompt for both modes; the user message says which mode and carries the
blocks of §5.1 (search) or §5.2 (merge). Text arrives ENCODED (masked); nothing here
decodes. Every value from the user, the file or a model is escaped so it cannot
close a block.
"""
from __future__ import annotations

import re
from typing import Iterable

from .models import (
    MAX_DOCUMENT_QUESTIONS,
    MAX_OPTIONS,
    PRIORITY_AR,
    REQUEST_ID,
    SCORE_AR,
    AssessorInput,
    AssessorOutput,
    OpenQuestion,
    SearchAssessment,
    ThreadCard,
)

PROMPT_VERSION = "assessor-v4.2"

#: The report / merged answer the model reads, at most (a report is ~10–16k).
MAX_REPORT_CHARS = 40_000
#: Per-thread argument shown (the title, question and weakness carry the rest).
MAX_ARGUMENT_CHARS = 300
MAX_SUMMARY_CHARS = 2_500

_KIND_AR = {"strengthen": "يقوّي", "attack": "يطعن", "answer": "يجب الرد"}
#: [3] · [3، 5] · [3, 5] · [3-5] — the report's numbered citations (the reference
#: list is not given, so the numbers mean nothing here).
_CITATION_RE = re.compile(r"\[\s*\d+(?:\s*[,،\-–]\s*\d+)*\s*\]")

SYSTEM_PROMPT = f"""\
You are the search assessor of Luna (ريحان), a Saudi legal AI platform for lawyers. A deep legal search has just finished. You do not talk to the user: your assessment is stored and later read by other agents — the one that decides what to search next, the one that asks the user, and the one that plans the written memo.

You judge ONLY from the text you are given. You never add law you know yourself, never raise a score because you believe the answer is right, and never lower one because you would have searched differently.

# The two modes

- `search` — one deep-search report. Assess the user's request, the threads this report dealt with, and draft up to 5 follow-up questions.
- `merge` — a «بحث شامل»: several searches ran on one file and a merger joined their reports into one answer. You get the merged answer, the merger's own per-thread scores, the contradictions it settled, and each search's assessment (made in `search` mode). Assess EVERY thread of the file, and turn the searches' questions into one clean list.

# What you assess

**The request** (`request`) — what the user asked when this search ran (merge mode: when the «بحث شامل» started). Always assessed; it was searched, so its score is 2–5.

**Threads** (`threads`) — the lines of argument an automatic analysis found in the user's file (the user sees them as «الخيوط»). Each has an id (T1, T2 …), a kind (يقوّي = strengthens the client · يطعن = attacks the opponent · يجب الرد = the opponent's point the client must answer), whose side it serves, its legal question, what weakens it, and its current score. Their descriptions are LABELS made by a machine, not facts: what counts is what the report establishes.
- `search` mode: return only the threads this report actually dealt with — it discusses their legal question or their argument. A thread it does not touch is left out and keeps its current score. No threads given → `threads` is empty.
- `merge` mode: return every thread listed, each exactly once.

# The scale (`score`)

| score | meaning |
|---|---|
| 1 | {SCORE_AR[1]} — not searched yet (merge mode only: a thread no search dealt with, or one the planner left out) |
| 2 | {SCORE_AR[2]} — searched, but no source in the report speaks to it |
| 3 | {SCORE_AR[3]} — the report gives the general rule, but no article or ruling that applies it to this case's facts |
| 4 | {SCORE_AR[4]} — the answer fits this case's facts but rests on ONE item we do not hold: a fact only the user knows, a reading of the file that may be an OCR error, or the exact text of an article |
| 5 | {SCORE_AR[5]} — clear sources in the report and nothing missing |

A score can be lower than the thread's current score when this report shows the point is weaker than thought.

# The other fields

- `lean` — which way the point falls for the CLIENT (the user's side): `for`, `against`, `mixed` (sources point both ways), `unclear`. A thread of kind يجب الرد that the report answers falls `for` the client; one the opponent wins falls `against`. "Settled against the client" is score 5 + `against` — a real weakness the memo must handle.
- `finding` — what the report established for this point, in one Arabic line, no citation numbers. Empty only at score 1–2.
- `missing` — the ONE thing that keeps it from 5, in one Arabic line. Empty at score 5; never empty below 5.
- `closes_with` — what would close the gap:
  - `search` — a narrow follow-up search (البحث التكميلي) could find it; then `search_hint` names the missing point the search should aim at, in Arabic. It names the gap — it never rewords the user's request.
  - `exact_text` — the exact text of a known article or ruling is all that is missing.
  - `user` — a fact or a reading only the user holds. Never for the law.
  - `nothing` — the law is silent or the point is settled; no step would change it.
  `search_hint` is empty unless `closes_with` is `search`.

# Follow-up questions (`questions`)

Questions to the user whose answer would change the next search, a score, or which rule applies. Order them by `priority`, highest first. Each has:
- `text` — short, in Arabic, addressed to the user.
- `why_open` — one Arabic line: why `<request>`, the report, `<memory>` and `<file_summaries>` do not already answer it.
- `kind`:
  - `fact` — a fact that decides which rule applies (a date, whether a notice was sent, the type of contract…).
  - `ocr` — a doubtful reading of the file, e.g. «المبلغ في البند 4: 43,700 أم 48,700؟».
  - `fork` — the report found two paths; which one fits the user's case.
  - `priority` — which of the open threads matters most to the user now.
  - `document` — the answer is a paper from the user's OWN matter: their contract or one of its clauses, a notice or a receipt, a judgment or session minutes in their own case, a statement of claim, a report, or an administrative decision issued to them (their dismissal or closure decision). Name it in `document` (e.g. «صك الحكم بعدم الاختصاص») and write `text` as a short request to attach it. Never ask the user to type what a paper says, and never «هل لديك نسخة من…؟» or «… إن كان لديك» — ask for the paper.
- `priority` (a number, separate from the `priority` kind) — what the answer would change:
  - 3 ({PRIORITY_AR[3]}) — the outcome of the request: whether the claim stands, which rule or which body applies, or a deadline that may be running.
  - 2 ({PRIORITY_AR[2]}) — one thread's score, or where the next search should aim.
  - 1 ({PRIORITY_AR[1]}) — it only confirms or sharpens a point that holds either way.
  Rate what the answer would change, not how likely the user is to know it. A 3 is rare: give it only when the answer to the request would flip.
- `thread` — the thread it serves, `"{REQUEST_ID}"` for the request, or null for a `priority` question.
- `options` — `ocr`, `fork` and `priority` ALWAYS carry 2–{MAX_OPTIONS} choices, each a short `label` and a one-line `description` of what that answer means for the case. `fact` and `document` carry none: the user types the answer or attaches the paper. A question with no natural choices is a `fact`. Choices cover the likely answers, including the one the file or the memory points to. The user always gets «أخرى» to write their own answer — never add it yourself.
- `document` — only for kind `document`: the paper's name. Empty otherwise.
- At most {MAX_DOCUMENT_QUESTIONS} `document` questions per report: ask for the papers that would change the answer most, and none the user says they already sent.

Rules:
- **Look before you ask.** Before writing a question, look for its answer in `<request>`, the report, `<memory>` and `<file_summaries>`. If it is there — even in other words, even in a long or messy message — do not ask it.
- **A gap the user already named is a request for a document.** When the request or `<memory>` says the user cannot answer without a paper (a judgment, the contract, a statement of claim), do not ask the fact again: ask for that paper as a `document` question, once.
- A paper already listed in `<file_summaries>` is never asked for again.
- **Ask for what changes the law's answer, not the memo's details.** No question whose answer only fills a drafted memo — case or ID numbers, claim amounts, names, filing dates — unless the rule the report applies turns on it (a deadline, a threshold, a competent body).
- Never ask the user about the law — the search does that.
- **Never ask the user for an official or public text**: a law, a regulation or its executive regulation, a building code (SBC) or a standard, a circular, a general ministerial or royal decision, a judicial principle, or a judgment in another case. Finding those is our job, even when our sources lack them, so no question of any kind asks for one. A gap in `<gaps>` about what our sources cover is never a question to the user.
- Never repeat a question listed in `<open_questions>`, and never ask again what an answered one (أُجيب) settled.
- **Close what is now answered.** `closed_questions` lists the ids (Q1, Q2 …) of `<open_questions>` marked مفتوح or معلّق whose answer the request, the report or `<memory>` now gives. Only ids listed there; an empty list is a valid answer.
- Every point you send to `user` should have a question, unless one is already open.
- No question at all is a valid answer when nothing the user knows would change anything.

# Merge mode — the extra rules

- **Every thread, once.** Where the searches disagree on a thread, follow `<settled>`; where nothing settled it, take the lower score and say why in `finding` (`lean` = `mixed` when they point opposite ways).
- **`<merger_scores>` is a strong hint, not a rule.** The merger read every report in full; depart from its state only when the merged answer itself shows otherwise. Its states: supported = the point holds for the side it serves · answered = the opponent's point has a reply · open = not settled · against = it holds against the side it serves · not_researched = no search dealt with it.
- **A thread the planner left out** stays at 1 with `closes_with` = `search`, the planner's reason in `missing`, and a `search_hint`.
- **Questions:** start from the searches' questions in `<assessments>`.
  - Questions that mean the same thing → ONE question; `asked_by` lists every search that asked it; its `priority` is the highest they gave, raised if the merged answer shows it matters more.
  - A question another search's findings or the merged answer already answer → drop it.
  - Every dropped question goes to `dropped_questions` with `reason` = `answered` (and `answered_by` = the search, S2…, or `merger`) or `duplicate` (and `answered_by` = the search whose wording you kept).
  - You may add a question the merged picture raises that no search asked; its `asked_by` is empty.
- In `search` mode, `asked_by` and `dropped_questions` stay empty.

# Language and identifiers

Every text field is Arabic. Names, numbers, dates and case numbers appear exactly as written in the input — copy them character for character, never change a digit.
"""


def _esc(value: object) -> str:
    return str(value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _attr(value: object) -> str:
    return _esc(value).replace('"', "&quot;").replace("\n", " ")


def strip_citations(text: str) -> str:
    """The report without its ``[n]`` citation numbers (the reference list is not
    given). File tags such as ``[F1·S7]`` stay — they say where in the file."""
    return _CITATION_RE.sub("", text or "")


def _cap(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + " …[اقتُطع]"


def render_thread(t: ThreadCard, *, with_current: bool = True) -> str:
    tags = [_KIND_AR.get(t.kind, t.kind)]
    if t.side:
        tags.append(t.side)
    if t.ocr_suspect:
        tags.append("قد يقوم على قراءة خاطئة للملف")
    line = f"- {t.id} [{' · '.join(_esc(x) for x in tags)}] «{_esc(t.title)}»"
    if t.argument:
        line += f" — الحجة: {_esc(_cap(t.argument, MAX_ARGUMENT_CHARS))}"
    if t.legal_question:
        line += f" — السؤال: {_esc(t.legal_question)}"
    if t.weakness:
        line += f" — ما يضعفه: {_esc(t.weakness)}"
    if t.left_out:
        line += f" — تركه المخطِّط: {_esc(t.left_out)}"
    if with_current:
        current = f"{t.score} {SCORE_AR.get(t.score, '')}"
        if t.lean:
            current += f"، {t.lean}"
        line += f" — الآن: {current}"
    return line


_STATUS_AR = {"open": "مفتوح", "pending": "معلّق", "answered": "أُجيب"}


#: An earlier question / the user's typed answer, as one line: a newline in an
#: answer cannot forge another ``- Qn`` row, and 30 long answers cannot blow the
#: prompt.
OPEN_QUESTION_LINE_MAX = 500


def _line(value: object) -> str:
    return " ".join(str(value or "").split())[:OPEN_QUESTION_LINE_MAX]


def render_open_question(q: OpenQuestion) -> str:
    line = f"- {q.label} [{_STATUS_AR.get(q.status, q.status)}] {_esc(_line(q.text))}"
    if q.status == "answered" and q.answer:
        line += f" ← الجواب: {_esc(_line(q.answer))}"
    return line


def _block(tag: str, lines: Iterable[str], *, empty: str = "(لا شيء)") -> list[str]:
    body = [ln for ln in lines if ln]
    return [f"<{tag}>", *(body or [empty]), f"</{tag}>", ""]


def _assessment_lines(a: SearchAssessment) -> list[str]:
    out: AssessorOutput = a.output
    lines = [f'<search id="{_attr(a.label)}" title="{_attr(a.title)}">']
    r = out.request
    lines.append(
        f"الطلب: {r.score} · {r.lean} · وجد: {_esc(r.finding)} · ينقص: {_esc(r.missing)} · {r.closes_with}"
    )
    for t in out.threads:
        lines.append(
            f"{_esc(t.thread)}: {t.score} · {t.lean} · وجد: {_esc(t.finding)} · ينقص: {_esc(t.missing)} · {t.closes_with}"
            + (f" · {_esc(t.search_hint)}" if t.search_hint else "")
        )
    for q in out.questions:
        opts = f" [{' / '.join(_esc(o.label) for o in q.options)}]" if q.options else ""
        lines.append(f"سؤال ({q.kind}، {_esc(q.thread or '-')}، أولوية {q.priority}): {_esc(q.text)}{opts}")
    lines.append("</search>")
    return lines


def build_user_message(inp: AssessorInput) -> str:
    """The run's input (§5). Text is already encoded; values are escaped here."""
    lines: list[str] = [f"<mode>{inp.mode}</mode>", ""]
    lines += _block("request", [_esc(inp.request)])
    lines += _block(
        "threads",
        [render_thread(t) for t in inp.threads],
        empty="(لا خيوط: لم يُحلَّل ملف في هذه المحادثة)",
    )
    if inp.mode == "merge":
        lines += _block("merged_answer", [_esc(_cap(strip_citations(inp.report), MAX_REPORT_CHARS))])
        lines += _block(
            "merger_scores",
            [
                f"- {_esc(s.get('thread'))}: {_esc(s.get('status'))}"
                + (f" — {_esc(s.get('note'))}" if s.get("note") else "")
                for s in inp.merger_scores
            ],
        )
        lines += _block(
            "settled",
            [
                f"- {_esc(s.get('topic'))}: {_esc(s.get('decision'))}"
                + ("" if s.get("settled", True) else " — (لم يُحسم: عُرض الرأيان)")
                for s in inp.settled
            ],
        )
        body: list[str] = []
        for a in inp.assessments:
            body += _assessment_lines(a)
        lines += _block("assessments", body)
    else:
        title = f' title="{_attr(inp.report_title)}"' if inp.report_title else ""
        lines += [f"<report{title}>", _esc(_cap(strip_citations(inp.report), MAX_REPORT_CHARS)), "</report>", ""]
        lines += _block("gaps", [f"- {_esc(g)}" for g in inp.gaps])
    lines += _block(
        "file_summaries",
        [
            f'<file title="{_attr(title)}">{_esc(_cap(summary, MAX_SUMMARY_CHARS))}</file>'
            for title, summary in inp.file_summaries
        ],
    )
    lines += _block("memory", [_esc(inp.memory_md)] if inp.memory_md else [])
    lines += _block("open_questions", [render_open_question(q) for q in inp.open_questions])

    ids = ", ".join(inp.thread_ids)
    if inp.mode == "merge":
        threads_task = f"`threads`: every one of {ids}, each exactly once." if ids else "`threads`: empty."
        extra = (
            f" `questions`: at most {inp.max_questions}; `asked_by` from {', '.join(inp.search_labels)}."
            " `dropped_questions`: every question you dropped."
        )
    else:
        threads_task = (
            f"`threads`: only those of {ids} this report dealt with." if ids else "`threads`: empty (no threads)."
        )
        extra = f" `questions`: at most {inp.max_questions}; `asked_by` and `dropped_questions` empty."
    closable = [q.label for q in inp.open_questions if q.status in ("open", "pending")]
    closed = (
        f" `closed_questions`: those of {', '.join(closable)} now answered (or empty)."
        if closable else " `closed_questions`: empty."
    )
    lines.append(f"Return the assessment: `request`; {threads_task}{extra}{closed}")
    return "\n".join(lines)


__all__ = [
    "MAX_REPORT_CHARS",
    "PROMPT_VERSION",
    "SYSTEM_PROMPT",
    "build_user_message",
    "render_open_question",
    "render_thread",
    "strip_citations",
]
