"""Beside the responder (plan §15.4 b, D21/D22/D35): the model runs before its
report is published, the rows wait for the item id, the reply waits up to the
ceiling, and a late run still stores its rows and names them on the reply."""
from __future__ import annotations

import asyncio
import contextlib

import pytest

from agents.memory.angle_mapper.tests.fake_supabase import FakeSupabase
from agents.memory.search_assessor import runner
from agents.memory.search_assessor.agent import clean
from agents.memory.search_assessor.store import ASSESSMENTS_TABLE, QUESTIONS_TABLE

from .helpers import CONV, USER, card, output, question, search_input


@pytest.fixture
def env(monkeypatch):
    state: dict = {"out": output(questions=[question("متى وصلكم الإشعار؟")]), "gate": None, "inputs": []}
    monkeypatch.setattr(runner, "search_assessor_enabled", lambda _u: True)
    monkeypatch.setattr(runner, "load_threads", lambda *_a: ([card(1)], []))
    monkeypatch.setattr(runner, "load_conversation_questions", lambda *_a, **_k: [])
    monkeypatch.setattr(runner, "_memory_md", lambda *_a: "")
    monkeypatch.setattr(runner, "collect_llm_calls", lambda *_a, **_k: contextlib.nullcontext())

    async def fake_assess(inp, _timeout):
        state["inputs"].append(inp)
        if state["gate"] is not None:
            await state["gate"].wait()
        return state["out"]

    monkeypatch.setattr(runner, "_assess", fake_assess)
    runner._WRITE_LOCKS.clear()
    return state


def _start(db):
    return runner.start_beside_assessment(
        supabase=db, user_id=USER, conversation_id=CONV, message_id="reply-1",
        request="الطلب", report="التقرير", report_title="عنوان", gaps=["نقص"],
    )


def _db() -> FakeSupabase:
    return FakeSupabase({"messages": [{
        "message_id": "reply-1", "conversation_id": CONV, "role": "assistant",
        "created_at": "2026-12-09T10:00:00+00:00", "metadata": {"next_steps": [{"kind": "open"}]},
    }]})


async def _until(check, timeout=2.0):
    end = asyncio.get_running_loop().time() + timeout
    while not check():
        assert asyncio.get_running_loop().time() < end, "timed out"
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_off_for_the_user_starts_nothing(monkeypatch) -> None:
    monkeypatch.setattr(runner, "search_assessor_enabled", lambda _u: False)
    assert _start(FakeSupabase()) is None


@pytest.mark.asyncio
async def test_bound_run_stores_under_the_report_and_the_reply(env) -> None:
    db = _db()
    a = _start(db)
    assert env["inputs"] == [] or env["inputs"][0].item_id == ""      # starts before the publish
    a.mark_reply_ready()
    a.bind(item_id="report-9")
    rows = await a.questions()
    assert [r["text"] for r in rows] == ["متى وصلكم الإشعار؟"]
    q = db.tables[QUESTIONS_TABLE][0]
    assert (q["message_id"], q["assessment_item_id"], q["status"], q["seq"]) == ("reply-1", "report-9", "open", 1)
    assert db.tables[ASSESSMENTS_TABLE][0]["item_id"] == "report-9"
    # Normal path: message_service names them on the reply from the event at
    # `done` — the runner never writes the reply (one writer, no race).
    assert db.tables["messages"][0]["metadata"] == {"next_steps": [{"kind": "open"}]}


@pytest.mark.asyncio
async def test_not_published_stores_nothing(env) -> None:
    db = _db()
    a = _start(db)
    a.drop()
    assert await a.questions() == []
    assert db.tables[ASSESSMENTS_TABLE] == [] and db.tables[QUESTIONS_TABLE] == []
    assert (await a.task).error == "not_published"


@pytest.mark.asyncio
async def test_past_the_ceiling_the_reply_goes_and_the_rows_land_later(env, monkeypatch) -> None:
    monkeypatch.setattr(runner, "_LATE_NOTE_POLL_S", 0.01)
    db = _db()
    env["gate"] = asyncio.Event()
    a = _start(db)
    a.mark_reply_ready()
    a.bind(item_id="report-9")
    assert await a.questions(ceiling_s=0.05) is None                  # late path
    assert not a.task.done()                                          # never cancelled
    env["gate"].set()
    result = await a.task
    assert result.ok and len(result.question_rows) == 1
    await asyncio.sleep(0.05)
    meta = db.tables["messages"][0]["metadata"]
    assert "follow_up_questions" not in meta                          # waits for the reply's own save
    meta["follow_up_questions_pending"] = True                        # message_service at `done`
    await _until(lambda: db.tables["messages"][0]["metadata"].get("follow_up_questions_pending") is False)
    meta = db.tables["messages"][0]["metadata"]
    assert len(meta["follow_up_questions"]) == 1 and meta["next_steps"] == [{"kind": "open"}]
    assert db.tables[QUESTIONS_TABLE][0]["status"] == "open"


@pytest.mark.asyncio
async def test_late_rows_the_user_moved_past_land_pending(env, monkeypatch) -> None:
    monkeypatch.setattr(runner, "_LATE_NOTE_POLL_S", 0.01)
    db = _db()
    db.tables["messages"][0]["metadata"]["follow_up_questions_pending"] = True
    db.tables["messages"].append({"message_id": "user-2", "conversation_id": CONV, "role": "user",
                                  "created_at": "2026-12-09T10:05:00+00:00", "metadata": {}})
    env["gate"] = asyncio.Event()
    a = _start(db)
    a.mark_reply_ready()
    a.bind(item_id="report-9")
    assert await a.questions(ceiling_s=0.01) is None
    env["gate"].set()
    await a.task
    await _until(lambda: db.tables["messages"][0]["metadata"].get("follow_up_questions_pending") is False)
    assert db.tables[QUESTIONS_TABLE][0]["status"] == "pending"


@pytest.mark.asyncio
async def test_the_ceiling_counts_from_the_reply(env, monkeypatch) -> None:
    env["gate"] = asyncio.Event()
    a = _start(_db())
    a.bind(item_id="report-9")
    a.reply_ready_at = runner.time.monotonic() - 100                  # the responder ended long ago
    assert await a.questions(ceiling_s=45) is None                    # no wait left
    env["gate"].set()
    await a.task


@pytest.mark.asyncio
async def test_wait_for_questions_edges() -> None:
    assert await runner.wait_for_questions(None) == []

    async def boom():
        raise RuntimeError("x")

    t = asyncio.get_running_loop().create_task(boom())
    with contextlib.suppress(RuntimeError):
        await t
    assert await runner.wait_for_questions(t) == []


def test_at_most_two_document_questions() -> None:
    docs = [question(f"أرفق المستند {n}.", kind="document", document=f"مستند {n}", priority=2) for n in range(4)]
    out = clean(search_input(), output(questions=[*docs, question("سؤال حقيقة؟")]))
    assert [q.kind for q in out.questions].count("document") == 2
    assert "سؤال حقيقة؟" in [q.text for q in out.questions]
