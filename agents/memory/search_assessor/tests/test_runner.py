"""The runner: scheduling, the two modes, storing (plan §4, §7)."""
from __future__ import annotations

import asyncio
import contextlib

import pytest

from agents.memory.angle_mapper.tests.fake_supabase import FakeSupabase
from agents.memory.search_assessor import runner, store
from agents.memory.search_assessor.models import AssessorResult
from agents.memory.search_assessor.prompts import PROMPT_VERSION
from agents.memory.search_assessor.store import ASSESSMENTS_TABLE, QUESTIONS_TABLE, THREADS_TABLE
from agents.tool_repository.citation_scan import TitleIndex

from .helpers import CONV, MAP_A, MAP_B, USER, card, output, question, thread


@pytest.fixture
def env(monkeypatch):
    """Flag on, no DB context except the given cards, and a scripted model."""
    state: dict = {"cards": [card(1), card(2), card(3, map_id=MAP_B, seq=1)], "outputs": {}, "inputs": [], "fail": set()}

    monkeypatch.setattr(runner, "search_assessor_enabled", lambda _u: True)
    monkeypatch.setattr(runner, "load_threads", lambda *_a: (list(state["cards"]), [
        {"item_id": "f1", "title": "لائحة", "summary": "ملخص الملف"}]))
    monkeypatch.setattr(runner, "load_conversation_questions", lambda *_a, **_k: [])
    monkeypatch.setattr(runner, "_memory_md", lambda *_a: "")
    monkeypatch.setattr(runner, "collect_llm_calls", lambda *_a, **_k: contextlib.nullcontext())

    async def fake_assess(inp, _timeout):
        state["inputs"].append(inp)
        if inp.item_id in state["fail"]:
            raise RuntimeError("model down")
        return state["outputs"].get(inp.item_id) or output()

    monkeypatch.setattr(runner, "_assess", fake_assess)
    runner._SEARCH_TASKS.clear()
    runner._WRITE_LOCKS.clear()   # an asyncio.Lock binds to the loop it first waits on
    return state


def _schedule(db, item_id: str, **kw):
    return runner.schedule_search_assessment(
        supabase=db, user_id=USER, conversation_id=CONV, item_id=item_id,
        request="الطلب", report="التقرير [1]", report_title="عنوان", gaps=["نقص", " "], message_id="m1", **kw,
    )


@pytest.mark.asyncio
async def test_off_for_the_user_schedules_nothing(monkeypatch) -> None:
    monkeypatch.setattr(runner, "search_assessor_enabled", lambda _u: False)
    assert _schedule(FakeSupabase(), "r1") is None


@pytest.mark.asyncio
async def test_search_mode_stores_assessment_and_touched_threads(env) -> None:
    db = FakeSupabase()
    env["outputs"]["r1"] = output(threads=[thread("T2", 4, closes_with="user", search_hint="")],
                                  questions=[question("متى وصلكم الإشعار؟", thread="T2")])
    task = _schedule(db, "r1")
    result = await task
    assert isinstance(result, AssessorResult) and result.ok and result.threads_written == 1

    inp = env["inputs"][0]
    assert inp.mode == "search" and inp.gaps == ["نقص"]
    assert [t.id for t in inp.threads] == ["T1", "T2", "T3"]          # every thread of the conversation
    assert inp.file_summaries == [("لائحة", "ملخص الملف")]

    row = db.tables[ASSESSMENTS_TABLE][0]
    assert (row["item_id"], row["mode"], row["prompt_version"]) == ("r1", "search", PROMPT_VERSION)
    assert row["questions"][0]["why_open"]                                 # stored with the question
    assert row["questions"][0]["status"] == "open" and row["questions"][0]["thread"] == "T2"
    rows = db.tables[THREADS_TABLE]
    assert [(r["map_id"], r["angle_seq"], r["score"], r["source"]) for r in rows] == [(MAP_A, 2, 4, "assessor")]
    # an ordinary search's questions are put to the user: one row each, under the reply
    shown = db.tables[QUESTIONS_TABLE]
    assert [(q["text"], q["message_id"], q["assessment_item_id"], q["status"], q["seq"]) for q in shown] == [
        ("متى وصلكم الإشعار؟", "m1", "r1", "open", 1)]
    assert result.question_rows == shown
    # finished tasks stay findable for the merge step
    assert runner.pending_search_assessment("r1") is task


@pytest.mark.asyncio
async def test_search_failure_stores_nothing(env) -> None:
    db = FakeSupabase()
    env["fail"].add("r1")
    result = await _schedule(db, "r1")
    assert not result.ok and result.error == "RuntimeError"
    assert db.tables[ASSESSMENTS_TABLE] == [] and db.tables[THREADS_TABLE] == []


def _merger() -> dict:
    return {
        "angle_status": [{"angle": "A1", "status": "supported", "note": "ثابت"},
                         {"angle": "A2", "status": "open", "note": "لم يُحسم"},
                         {"angle": "A9", "status": "open", "note": "خارج الخريطة"}],
        "resolved": [{"topic": "المدة", "decision": "ثلاثون يوماً", "settled": True, "reports": [1, 2]}],
        "left_out": [{"angle": "A2", "title": "وجه 2", "why": "خارج النطاق"}],
    }


def _schedule_merge(db, reports, merger=None):
    return runner.schedule_merge_assessment(
        supabase=db, user_id=USER, conversation_id=CONV, merged_item_id="merged",
        merged_answer="الجواب المدمج", merger=merger if merger is not None else _merger(),
        map_id=MAP_A, request="ادرس القضية", reports=reports, message_id="m1",
    )


@pytest.mark.asyncio
async def test_merge_mode_waits_reads_assessments_and_writes_every_thread(env, monkeypatch) -> None:
    db = FakeSupabase({QUESTIONS_TABLE: [{
        "question_id": "old-q", "conversation_id": CONV, "user_id": USER, "created_at": "2026-11-30",
        "text": "سؤال قديم مفتوح؟", "status": "open",
    }]})
    # the real reader: the «بحث شامل» searches write no question rows (shown=False),
    # so only the older question is already asked
    monkeypatch.setattr(runner, "load_conversation_questions", store.load_conversation_questions)
    env["outputs"]["r1"] = output(threads=[thread("T1", 3)], questions=[question("س الأول؟")])
    env["outputs"]["r2"] = output(threads=[thread("T1", 5)], questions=[question("س الثاني؟")])
    env["outputs"]["merged"] = output(
        threads=[thread("T1", 5), thread("T2", 1, finding="", missing="خارج النطاق", search_hint="ابحث")],
        questions=[question("س الأول؟", asked_by=["S1", "S2"])],
    )
    t1, t2 = _schedule(db, "r1", shown=False), _schedule(db, "r2", shown=False)
    merge = _schedule_merge(db, [("r1", "بحث 1"), ("r2", "بحث 2")])
    result = await merge
    assert t1.done() and t2.done() and result.ok

    inp = env["inputs"][-1]
    assert inp.mode == "merge"
    assert [q.text for q in inp.open_questions] == ["سؤال قديم مفتوح؟"]   # not S1's / S2's own
    assert [t.id for t in inp.threads] == ["T1", "T2"]                 # the plan's map only
    assert inp.threads[1].left_out == "خارج النطاق"
    assert inp.merger_scores == [{"thread": "T1", "status": "supported", "note": "ثابت"},
                                 {"thread": "T2", "status": "open", "note": "لم يُحسم"}]
    assert [a.label for a in inp.assessments] == ["S1", "S2"] and inp.max_questions == 8
    assert inp.settled[0]["topic"] == "المدة"

    rows = {r["item_id"]: r for r in db.tables[ASSESSMENTS_TABLE]}
    assert rows["merged"]["mode"] == "merge" and rows["merged"]["source_items"] == ["r1", "r2"]
    # the merged question survived the clean-up although S1 had asked it
    assert [q["text"] for q in rows["merged"]["questions"]] == ["س الأول؟"]
    assert rows["merged"]["questions"][0]["asked_by"] == ["S1", "S2"]
    assert [q["status"] for q in rows["r1"]["questions"]] == ["merged"]   # superseded
    assert [q["status"] for q in rows["r2"]["questions"]] == ["merged"]
    threads = {(r["map_id"], r["angle_seq"]): r for r in db.tables[THREADS_TABLE]}
    assert threads[(MAP_A, 1)]["source"] == "assessor_merge" and threads[(MAP_A, 1)]["score"] == 5
    assert [h["score"] for h in threads[(MAP_A, 1)]["history"]] == [3, 5]
    assert threads[(MAP_A, 2)]["score"] == 1 and (MAP_B, 1) not in threads


@pytest.mark.asyncio
async def test_merge_skipped_when_a_search_assessment_failed(env) -> None:
    db = FakeSupabase()
    env["fail"].add("r2")
    _schedule(db, "r1"), _schedule(db, "r2")
    result = await _schedule_merge(db, [("r1", "بحث 1"), ("r2", "بحث 2")])
    assert not result.ok and result.error == "search_assessment_failed"
    assert "merged" not in {r["item_id"] for r in db.tables[ASSESSMENTS_TABLE]}
    assert all(i.mode == "search" for i in env["inputs"])               # no merge call


@pytest.mark.asyncio
async def test_merge_skipped_when_a_search_was_never_assessed(env) -> None:
    db = FakeSupabase()
    _schedule(db, "r1")
    result = await _schedule_merge(db, [("r1", "بحث 1"), ("r2", "بحث 2")])
    assert not result.ok and result.error == "search_assessment_missing"


@pytest.mark.asyncio
async def test_merge_waits_no_longer_than_the_ceiling(env, monkeypatch) -> None:
    db = FakeSupabase()
    monkeypatch.setattr(runner, "MERGE_WAIT_S", 0.05)
    never = asyncio.get_running_loop().create_future()
    runner._SEARCH_TASKS["r1"] = asyncio.ensure_future(never)
    result = await _schedule_merge(db, [("r1", "بحث 1")])
    assert not result.ok and result.error == "search_assessment_timeout"
    runner._SEARCH_TASKS["r1"].cancel()


@pytest.mark.asyncio
async def test_no_merger_output_schedules_nothing(env) -> None:
    assert _schedule_merge(FakeSupabase(), [("r1", "بحث 1")], merger={}) is None


@pytest.mark.asyncio
async def test_merge_shows_only_its_own_questions(env) -> None:
    db = FakeSupabase()
    env["outputs"]["r1"] = output(questions=[question("س الأول؟")])
    env["outputs"]["merged"] = output(questions=[question("س المدمج؟", asked_by=["S1"])])
    _schedule(db, "r1", shown=False)
    result = await _schedule_merge(db, [("r1", "بحث 1")])
    assert result.ok
    assert [(q["text"], q["assessment_item_id"]) for q in db.tables[QUESTIONS_TABLE]] == [("س المدمج؟", "merged")]


@pytest.mark.asyncio
async def test_a_later_search_closes_what_it_answered(env, monkeypatch) -> None:
    db = FakeSupabase({QUESTIONS_TABLE: [
        {"question_id": "a", "conversation_id": CONV, "user_id": USER, "created_at": "2026-12-01",
         "text": "متى بُلّغت؟", "status": "pending"},
        {"question_id": "b", "conversation_id": CONV, "user_id": USER, "created_at": "2026-12-02",
         "text": "من الخصم؟", "status": "answered", "answer": {"choice": "البنك المركزي"}},
    ]})
    monkeypatch.setattr(runner, "load_conversation_questions", store.load_conversation_questions)
    env["outputs"]["r1"] = output().model_copy(update={"closed_questions": ["Q2"]})
    result = await _schedule(db, "r1")
    assert result.ok
    inp = env["inputs"][0]
    # newest first; the answered one carries its answer
    assert [(q.label, q.text, q.status, q.answer) for q in inp.open_questions] == [
        ("Q1", "من الخصم؟", "answered", "البنك المركزي"), ("Q2", "متى بُلّغت؟", "pending", "")]
    rows = {r["question_id"]: r for r in db.tables[QUESTIONS_TABLE]}
    assert (rows["a"]["status"], rows["a"]["closed_by"]) == ("closed", "search:r1")
    assert rows["b"]["status"] == "answered"


# --------------------------------------------------------------------------- the library check

_TITLES = TitleIndex([
    ("reg-labor", "نظام العمل"),
    ("reg-health", "التأمين الصحي"),
    ("reg-labor-exec", "اللائحة التنفيذية لنظام العمل"),
])


@pytest.mark.parametrize(("document", "reg_id"), [
    ("نظام العمل", "reg-labor"),
    ("نص المادة 77 من نظام العمل", "reg-labor"),
    ("المادتان 74 و75 من نظام العمل", "reg-labor"),
    ("الباب السادس من نظام العمل", "reg-labor"),
    ("اللائحة التنفيذية لنظام العمل", "reg-labor-exec"),
    # not in the library: kept (the prompt is what stops these)
    ("نص الباب السادس من كود ترشيد الطاقة SBC-601", None),
    ("اللائحة التنفيذية لنظام المرافعات الشرعية", None),
    # a library title inside the name of the user's own paper
    ("وثيقة التأمين الصحي", None),
    ("قرار الفصل الصادر وفق المادة 80 من نظام العمل", None),
    ("نظام العمل والعمال", None),
    ("عقد العمل الموقّع مع الشركة", None),
    ("صك الحكم بعدم الاختصاص", None),
])
def test_library_title_id_is_a_whole_title_match(document, reg_id) -> None:
    assert runner.library_title_id(document, _TITLES) == reg_id


def _documents() -> list:
    return [
        question("أرفق نص المادة 77 من نظام العمل.", kind="document", document="نص المادة 77 من نظام العمل", thread="T1"),
        question("أرفق عقد العمل الموقّع.", kind="document", document="عقد العمل الموقّع مع الشركة", thread="T1"),
        question("متى وصلكم الإشعار؟", thread="T1"),
    ]


@pytest.mark.asyncio
async def test_a_document_question_for_a_library_text_is_dropped(env, monkeypatch) -> None:
    db = FakeSupabase()
    monkeypatch.setattr(runner, "_library_titles", lambda _sb: _TITLES)
    logged: list[tuple[str, dict]] = []
    monkeypatch.setattr(runner._logfire, "info", lambda name, **kw: logged.append((name, kw)))
    env["outputs"]["r1"] = output(questions=_documents())
    result = await _schedule(db, "r1")
    assert result.ok
    kept = ["أرفق عقد العمل الموقّع.", "متى وصلكم الإشعار؟"]
    assert [q.text for q in result.output.questions] == kept
    assert [q["text"] for q in db.tables[ASSESSMENTS_TABLE][0]["questions"]] == kept
    assert [q["text"] for q in db.tables[QUESTIONS_TABLE]] == kept
    assert ("search_assessor.document_in_library",
            {"item_id": "r1", "conversation_id": CONV, "reg_id": "reg-labor"}) in logged


@pytest.mark.asyncio
async def test_no_library_match_keeps_every_question(env, monkeypatch) -> None:
    db = FakeSupabase()
    monkeypatch.setattr(runner, "_library_titles", lambda _sb: TitleIndex([("reg-x", "نظام المرور")]))
    env["outputs"]["r1"] = output(questions=_documents())
    result = await _schedule(db, "r1")
    assert result.ok and len(result.output.questions) == 3
    assert len(db.tables[QUESTIONS_TABLE]) == 3


@pytest.mark.asyncio
async def test_a_failed_library_lookup_keeps_the_questions(env, monkeypatch) -> None:
    db = FakeSupabase()

    def broken(_sb):
        raise RuntimeError("library down")

    monkeypatch.setattr(runner, "_library_titles", broken)
    env["outputs"]["r1"] = output(questions=_documents())
    result = await _schedule(db, "r1")
    assert result.ok and result.error == ""
    assert [q.document for q in result.output.questions[:2]] == ["نص المادة 77 من نظام العمل", "عقد العمل الموقّع مع الشركة"]
    assert len(db.tables[QUESTIONS_TABLE]) == 3


@pytest.mark.asyncio
async def test_no_document_question_reads_no_library(env, monkeypatch) -> None:
    def must_not_load(_sb):
        raise AssertionError("the title index was read with no document question")

    monkeypatch.setattr(runner, "_library_titles", must_not_load)
    env["outputs"]["r1"] = output(questions=[question("متى وصلكم الإشعار؟", thread="T1")])
    result = await _schedule(FakeSupabase(), "r1")
    assert result.ok and len(result.output.questions) == 1
