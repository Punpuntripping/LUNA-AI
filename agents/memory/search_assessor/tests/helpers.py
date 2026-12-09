"""Shared builders for the search assessor tests."""
from __future__ import annotations

from typing import Any

from agents.memory.search_assessor.models import (
    Assessed,
    AssessorInput,
    AssessorOutput,
    FollowUpQuestion,
    OpenQuestion,
    SearchAssessment,
    ThreadAssessment,
    ThreadCard,
)

CONV = "11111111-1111-1111-1111-111111111111"
USER = "22222222-2222-2222-2222-222222222222"
MAP_A = "aaaaaaaa-0000-0000-0000-000000000001"
MAP_B = "bbbbbbbb-0000-0000-0000-000000000002"


def card(n: int, *, map_id: str = MAP_A, seq: int | None = None, **kw: Any) -> ThreadCard:
    base = dict(
        id=f"T{n}", map_id=map_id, seq=seq if seq is not None else n, title=f"خيط {n}",
        kind="strengthen", side="لصالح الموكّل", legal_question=f"سؤال {n}؟",
    )
    base.update(kw)
    return ThreadCard(**base)


def point(score: int = 3, **kw: Any) -> dict:
    base = dict(
        score=score,
        lean="for",
        finding="" if score <= 2 else "قاعدة عامة",
        missing="" if score == 5 else "تطبيقها على الوقائع",
        closes_with="search" if score < 5 else "nothing",
        search_hint="أحكام في المسألة" if score < 5 else "",
    )
    base.update(kw)
    return base


def thread(tid: str, score: int = 3, **kw: Any) -> ThreadAssessment:
    return ThreadAssessment(thread=tid, **point(score, **kw))


def question(text: str = "متى وصلكم الإشعار؟", **kw: Any) -> FollowUpQuestion:
    base = dict(text=text, why_open="لم يرد في الطلب ولا في الذاكرة.", kind="fact", priority=2, thread="T1")
    base.update(kw)
    # Choices may be given as plain labels.
    base["options"] = [{"label": o} if isinstance(o, str) else o for o in base.get("options") or []]
    return FollowUpQuestion(**base)


def asked(text: str, n: int = 1, *, status: str = "open", answer: str = "", qid: str | None = None) -> OpenQuestion:
    """A question already put to the user, as the next assessment sees it."""
    return OpenQuestion(label=f"Q{n}", question_id=qid or f"qid-{n}", text=text, status=status, answer=answer)


def output(*, request: dict | None = None, threads=(), questions=(), dropped=()) -> AssessorOutput:
    return AssessorOutput(
        request=Assessed(**(request or point(3))),
        threads=list(threads),
        questions=list(questions),
        dropped_questions=list(dropped),
    )


def search_input(cards=(), **kw: Any) -> AssessorInput:
    base = dict(
        mode="search", conversation_id=CONV, user_id=USER, item_id="item-1",
        request="هل اعتراضي في المدة؟", report="التقرير [1] يقول كذا [2، 3].",
        threads=list(cards),
    )
    base.update(kw)
    return AssessorInput(**base)


def merge_input(cards=(), n_searches: int = 2, **kw: Any) -> AssessorInput:
    base = dict(
        mode="merge", conversation_id=CONV, user_id=USER, item_id="merged-1",
        request="ادرس القضية", report="الجواب المدمج [1].", threads=list(cards),
        assessments=[
            SearchAssessment(label=f"S{i}", item_id=f"r{i}", title=f"بحث {i}", output=output())
            for i in range(1, n_searches + 1)
        ],
    )
    base.update(kw)
    return AssessorInput(**base)
