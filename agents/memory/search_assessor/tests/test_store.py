"""Storage (migration 238, plan §8)."""
from __future__ import annotations

from agents.memory.angle_mapper.tests.fake_supabase import FakeSupabase
from agents.memory.search_assessor.store import (
    ASSESSMENTS_TABLE,
    HISTORY_KEEP,
    QUESTIONS_TABLE,
    THREADS_TABLE,
    answer_text,
    apply_thread_scores,
    close_questions,
    insert_questions,
    load_conversation_questions,
    mark_questions_merged,
    write_assessment,
)

from .helpers import CONV, MAP_A, USER, card, thread


def _row(item_id: str, questions: list[dict], created_at: str = "2026-12-01T10:00:00") -> dict:
    return {"item_id": item_id, "conversation_id": CONV, "user_id": USER, "questions": questions, "created_at": created_at}


def test_write_assessment_replaces_by_item() -> None:
    db = FakeSupabase()
    assert write_assessment(db, {"item_id": "i1", "conversation_id": CONV, "user_id": USER, "mode": "search"})
    assert write_assessment(db, {"item_id": "i1", "conversation_id": CONV, "user_id": USER, "mode": "merge"})
    rows = db.tables[ASSESSMENTS_TABLE]
    assert len(rows) == 1 and rows[0]["mode"] == "merge"


def test_write_assessment_failure_is_false() -> None:
    assert write_assessment(FakeSupabase(fail={ASSESSMENTS_TABLE}), {"item_id": "i1"}) is False


def test_thread_rows_insert_then_update_with_history() -> None:
    db = FakeSupabase()
    cards = [card(1), card(2, seq=5)]
    n = apply_thread_scores(db, conversation_id=CONV, user_id=USER, cards=cards,
                            entries=[thread("T1", 3), thread("T9", 4)], source="assessor", item_id="r1")
    assert n == 1                                             # T9 unknown → skipped
    row = db.tables[THREADS_TABLE][0]
    assert (row["map_id"], row["angle_seq"], row["score"], row["title"]) == (MAP_A, 1, 3, "خيط 1")
    assert row["history"] == [] and row["last_item_id"] == "r1" and row["id"]

    n = apply_thread_scores(db, conversation_id=CONV, user_id=USER, cards=cards,
                            entries=[thread("T1", 5), thread("T2", 2)], source="assessor_merge", item_id="m1")
    assert n == 2
    rows = {(r["map_id"], r["angle_seq"]): r for r in db.tables[THREADS_TABLE]}
    t1 = rows[(MAP_A, 1)]
    assert (t1["score"], t1["source"], t1["last_item_id"]) == (5, "assessor_merge", "m1")
    assert [h["score"] for h in t1["history"]] == [3]
    assert rows[(MAP_A, 5)]["score"] == 2


def test_history_keeps_the_last_ten() -> None:
    db = FakeSupabase()
    for i in range(HISTORY_KEEP + 5):
        apply_thread_scores(db, conversation_id=CONV, user_id=USER, cards=[card(1)],
                            entries=[thread("T1", 2 + i % 4)], source="assessor", item_id=f"r{i}")
    assert len(db.tables[THREADS_TABLE][0]["history"]) == HISTORY_KEEP


def test_thread_rows_read_failure_writes_nothing() -> None:
    db = FakeSupabase(fail={THREADS_TABLE})
    assert apply_thread_scores(db, conversation_id=CONV, user_id=USER, cards=[card(1)],
                               entries=[thread("T1")], source="assessor", item_id="r1") == 0


def _q(qid: str, status: str, created_at: str, **kw) -> dict:
    return {"question_id": qid, "conversation_id": CONV, "user_id": USER, "text": f"س {qid}",
            "status": status, "created_at": created_at, **kw}


def test_conversation_questions_newest_first_without_closed() -> None:
    db = FakeSupabase({QUESTIONS_TABLE: [
        _q("a", "open", "2026-12-01T09:00:00"),
        _q("b", "closed", "2026-12-01T10:00:00"),
        _q("c", "answered", "2026-12-01T11:00:00"),
        _q("d", "pending", "2026-12-01T12:00:00"),
        {**_q("x", "open", "2026-12-01T13:00:00"), "conversation_id": "other"},
        {**_q("y", "open", "2026-12-01T14:00:00"), "user_id": "someone-else"},
    ]})
    assert [r["question_id"] for r in load_conversation_questions(db, CONV, USER)] == ["d", "c", "a"]


def test_conversation_questions_read_failure_is_empty() -> None:
    assert load_conversation_questions(FakeSupabase(fail={QUESTIONS_TABLE}), CONV, USER) == []


def test_answer_text() -> None:
    assert answer_text({"choice": "البنك المركزي", "text": "بصفته المشرف"}) == "البنك المركزي — بصفته المشرف"
    assert answer_text({"document_ids": ["d1"]}) == "أرفق المستند"
    assert answer_text(None) == "" and answer_text({}) == ""


def test_insert_and_close_questions() -> None:
    db = FakeSupabase({QUESTIONS_TABLE: [_q("done", "answered", "2026-12-01T08:00:00")]})
    assert insert_questions(db, [_q("a", "open", "2026-12-01T09:00:00"), _q("b", "pending", "2026-12-01T10:00:00")])
    assert insert_questions(db, []) is True
    assert close_questions(db, ["a", "b", "done"], user_id=USER, conversation_id=CONV, closed_by="search:r9") == 3
    rows = {r["question_id"]: r for r in db.tables[QUESTIONS_TABLE]}
    assert [(rows[k]["status"], rows[k].get("closed_by")) for k in ("a", "b")] == [("closed", "search:r9")] * 2
    assert rows["done"]["status"] == "answered" and not rows["done"].get("closed_by")   # answered stays
    assert close_questions(db, ["a"], user_id="someone-else", conversation_id=CONV, closed_by="x") == 1
    assert rows["a"]["closed_by"] == "search:r9"
    db.tables[QUESTIONS_TABLE].append(_q("c", "open", "2026-12-01T11:00:00"))
    close_questions(db, ["c"], user_id=USER, conversation_id="another-conversation", closed_by="x")
    assert {r["question_id"]: r for r in db.tables[QUESTIONS_TABLE]}["c"]["status"] == "open"


def test_question_writes_fail_softly() -> None:
    db = FakeSupabase(fail={QUESTIONS_TABLE})
    assert insert_questions(db, [_q("a", "open", "2026-12-01T09:00:00")]) is False
    assert close_questions(db, ["a"], user_id=USER, conversation_id=CONV, closed_by="x") == 0


def test_mark_questions_merged() -> None:
    db = FakeSupabase({ASSESSMENTS_TABLE: [
        _row("r1", [{"text": "س1", "status": "open"}, {"text": "س2", "status": "asked"}]),
        _row("r2", [{"text": "س3", "status": "merged"}]),
    ]})
    assert mark_questions_merged(db, ["r1", "r2", "missing"], user_id=USER) == 1
    rows = {r["item_id"]: r for r in db.tables[ASSESSMENTS_TABLE]}
    assert [q["status"] for q in rows["r1"]["questions"]] == ["merged", "asked"]
