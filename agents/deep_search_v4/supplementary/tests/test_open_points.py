"""«البحث التكميلي» — the planner's open points (plan supplementary_search.md §4.1).

Load (threads + report assessments, ids, the «أسئلة المتابعة» pre-mark, masking,
fail-soft), the ``<open_points>`` block, and the focus text handed downstream.
The DB is a fake; every row is synthetic.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from agents.deep_search_v4.supplementary import open_points as op
from agents.deep_search_v4.supplementary.open_points import (
    OpenPoint,
    load_open_points,
    render_focus,
    render_open_points,
)
from agents.memory.search_assessor import store as assessor_store
from agents.memory.search_assessor import threads as assessor_threads

USER = "user-1"
CONVO = "convo-1"
MAP_A = "map-a"
MAP_B = "map-b"
LATEST_MSG = "msg-latest"
FAKE_NATIONAL_ID = "5012349876"  # synthetic, matches the codec's ID pattern


# --------------------------------------------------------------------------- fake DB


class _Result:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, db: "FakeDB", table: str):
        self.db, self.table, self.filters, self.op, self.payload = db, table, [], "select", None
        self.desc = False

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self.filters.append((col, lambda v, val=val: v == val))
        return self

    def in_(self, col, vals):
        vals = list(vals)
        self.filters.append((col, lambda v, vals=vals: v in vals))
        return self

    def is_(self, col, _val):
        self.filters.append((col, lambda v: v is None))
        return self

    def order(self, _col, desc=False):
        self.desc = desc
        return self

    def limit(self, *_a, **_k):
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def execute(self):
        self.db.calls.append((self.table, list(self.filters)))
        if self.db.fail_on == self.table:
            raise RuntimeError("boom")
        if self.op == "insert":
            self.db.inserts.setdefault(self.table, []).append(self.payload)
            return _Result(self.payload)
        rows = [
            r for r in self.db.rows.get(self.table, [])
            if all(ok(r.get(col)) for col, ok in self.filters)
        ]
        return _Result(rows)


class FakeDB:
    def __init__(self, rows: dict | None = None, fail_on: str | None = None):
        self.rows = rows or {}
        self.fail_on = fail_on
        self.calls: list = []
        self.inserts: dict = {}

    def table(self, name):
        return _Query(self, name)


@dataclass
class _Prior:
    item_id: str
    wi_seq: int | None
    title: str


def _maps() -> list[dict]:
    """Two maps: A (angles 2, 1 — out of order on purpose) and B (angle 1)."""
    return [
        {
            "map": {"map_id": MAP_A, "user_id": USER, "client": {"side": "claimant"}},
            "angles": [
                {"seq": 2, "title": "خيط ثانٍ", "for_side": "claimant", "for_party": "المدعي"},
                {"seq": 1, "title": "خيط أول", "for_side": "respondent", "for_party": "شركة س"},
            ],
            "items": [{"item_id": "att-1"}],
        },
        {
            "map": {"map_id": MAP_B, "user_id": USER, "client": {}},
            "angles": [{"seq": 1, "title": f"خيط ثالث برقم {FAKE_NATIONAL_ID}", "for_party": "المدعى عليه"}],
            "items": [{"item_id": "att-2"}],
        },
    ]


@pytest.fixture
def threads_env(monkeypatch):
    """The assessor's thread readers, stubbed: two maps, one thread row (T2)."""
    monkeypatch.setattr(
        assessor_threads, "conversation_attachments",
        lambda *_a, **_k: [{"item_id": "att-1"}, {"item_id": "att-2"}],
    )
    monkeypatch.setattr(assessor_threads, "conversation_maps", lambda *_a, **_k: _maps())
    rows = {
        (MAP_A, 2): {
            "score": 3, "lean": "for", "finding": "قاعدة عامة تؤيد",
            "missing": "تاريخ الإشعار", "closes_with": "user", "search_hint": "",
        },
    }
    monkeypatch.setattr(assessor_store, "load_thread_rows", lambda *_a, **_k: dict(rows))
    return rows


def _db(*, answered_thread: str | None = None, assessment_item: str = "rep-4") -> FakeDB:
    rows: dict = {
        "search_assessments": [
            {
                "item_id": "rep-4", "user_id": USER, "conversation_id": CONVO,
                "request": {
                    "score": 3, "lean": "mixed", "finding": "المدة ثلاثون يوماً",
                    "missing": "بدء الحساب من التبليغ", "closes_with": "search",
                    "search_hint": "احتساب المدة من التبليغ الإلكتروني",
                },
            },
            # Another user's row for the same item: never read.
            {"item_id": "rep-2", "user_id": "someone-else", "conversation_id": CONVO,
             "request": {"score": 5, "finding": "x"}},
        ],
        "messages": [
            {"message_id": "msg-old", "conversation_id": CONVO, "role": "user"},
            {"message_id": LATEST_MSG, "conversation_id": CONVO, "role": "user"},
        ],
        "conversation_questions": [],
    }
    # The fake returns rows in insertion order; the loader takes the first of a
    # created_at DESC query, so the latest message goes first.
    rows["messages"].reverse()
    if answered_thread is not None:
        rows["conversation_questions"].append({
            "conversation_id": CONVO, "user_id": USER, "status": "answered",
            "answer_message_id": LATEST_MSG, "thread": answered_thread,
            "assessment_item_id": assessment_item,
        })
        # Answered by an earlier message: never marks.
        rows["conversation_questions"].append({
            "conversation_id": CONVO, "user_id": USER, "status": "answered",
            "answer_message_id": "msg-old", "thread": "T3", "assessment_item_id": assessment_item,
        })
    return FakeDB(rows)


PRIORS = [_Prior("rep-2", 2, "بحث سابق ٢"), _Prior("rep-4", 4, "بحث سابق ٤"), _Prior("rep-x", None, "بلا رقم")]


# --------------------------------------------------------------------------- load


def test_threads_then_reports_with_stable_ids(threads_env) -> None:
    points = load_open_points(_db(), user_id=USER, conversation_id=CONVO, prior_searches=PRIORS)
    assert [p.id for p in points] == ["T1", "T2", "T3", "R4"]
    # Map order, then angle seq — the assessor's numbering.
    assert [(p.map_id, p.seq) for p in points if p.kind == "thread"] == [(MAP_A, 1), (MAP_A, 2), (MAP_B, 1)]


def test_thread_without_a_row_is_score_one(threads_env) -> None:
    points = {p.id: p for p in load_open_points(_db(), user_id=USER, conversation_id=CONVO, prior_searches=PRIORS)}
    t1 = points["T1"]
    assert (t1.score, t1.finding, t1.missing, t1.lean) == (1, "", "", "")
    assert t1.side == "لصالح شركة س"
    t2 = points["T2"]
    assert (t2.score, t2.lean, t2.finding, t2.missing, t2.closes_with) == (
        3, "for", "قاعدة عامة تؤيد", "تاريخ الإشعار", "user",
    )
    assert t2.side == "لصالح الموكّل"


def test_report_point_only_with_an_assessment_of_this_user(threads_env) -> None:
    db = _db()
    points = {p.id: p for p in load_open_points(db, user_id=USER, conversation_id=CONVO, prior_searches=PRIORS)}
    r4 = points["R4"]
    assert (r4.kind, r4.item_id, r4.wi_seq, r4.title) == ("report", "rep-4", 4, "بحث سابق ٤")
    assert (r4.score, r4.lean, r4.closes_with) == (3, "mixed", "search")
    assert r4.search_hint == "احتساب المدة من التبليغ الإلكتروني"
    assert "R2" not in points  # another user's assessment row
    # Only the shown reports with an alias are asked for, scoped to the owner.
    (table, filters) = next(c for c in db.calls if c[0] == "search_assessments")
    assert {col for col, _ in filters} >= {"item_id", "user_id", "conversation_id"}


def test_no_prior_searches_no_report_read(threads_env) -> None:
    db = _db()
    points = load_open_points(db, user_id=USER, conversation_id=CONVO, prior_searches=[])
    assert [p.id for p in points] == ["T1", "T2", "T3"]
    assert not any(t == "search_assessments" for t, _ in db.calls)


def test_no_maps_and_no_assessments_is_empty(monkeypatch) -> None:
    monkeypatch.setattr(assessor_threads, "conversation_attachments", lambda *_a, **_k: [])
    db = FakeDB({"search_assessments": []})
    assert load_open_points(db, user_id=USER, conversation_id=CONVO, prior_searches=PRIORS) == []
    # Nothing to mark: no question read.
    assert not any(t == "conversation_questions" for t, _ in db.calls)


def test_missing_ids_return_empty_without_reads() -> None:
    db = FakeDB()
    assert load_open_points(db, user_id="", conversation_id=CONVO, prior_searches=PRIORS) == []
    assert load_open_points(db, user_id=USER, conversation_id="", prior_searches=PRIORS) == []
    assert db.calls == []


def test_fail_soft_on_any_error(threads_env) -> None:
    db = _db()
    db.fail_on = "search_assessments"
    assert load_open_points(db, user_id=USER, conversation_id=CONVO, prior_searches=PRIORS) == []


def test_question_read_failure_keeps_points(threads_env) -> None:
    db = _db(answered_thread="T2")
    db.fail_on = "conversation_questions"
    points = load_open_points(db, user_id=USER, conversation_id=CONVO, prior_searches=PRIORS)
    assert [p.id for p in points] == ["T1", "T2", "T3", "R4"]
    assert not any(p.answered_now for p in points)


def test_thread_cap(monkeypatch, threads_env) -> None:
    monkeypatch.setattr(op, "MAX_THREAD_POINTS", 2)
    points = load_open_points(_db(), user_id=USER, conversation_id=CONVO, prior_searches=[])
    assert [p.id for p in points] == ["T1", "T2"]


# --------------------------------------------------------------------------- pre-mark


def test_answer_to_a_thread_question_marks_that_thread(threads_env) -> None:
    points = {p.id: p for p in load_open_points(
        _db(answered_thread="T2"), user_id=USER, conversation_id=CONVO, prior_searches=PRIORS,
    )}
    assert points["T2"].answered_now is True
    # T3 was answered by an earlier message, not this one.
    assert points["T3"].answered_now is False
    assert points["R4"].answered_now is False


def test_answer_to_a_request_question_marks_its_report(threads_env) -> None:
    points = {p.id: p for p in load_open_points(
        _db(answered_thread="request", assessment_item="rep-4"),
        user_id=USER, conversation_id=CONVO, prior_searches=PRIORS,
    )}
    assert points["R4"].answered_now is True
    assert not any(p.answered_now for p in points.values() if p.kind == "thread")


def test_unknown_thread_marks_nothing(threads_env) -> None:
    points = load_open_points(
        _db(answered_thread="T9"), user_id=USER, conversation_id=CONVO, prior_searches=PRIORS,
    )
    assert not any(p.answered_now for p in points)


# --------------------------------------------------------------------------- masking


def test_real_text_is_encoded_and_fakes_persisted(threads_env) -> None:
    from backend.app.services.masking_service import reset_active_codec, set_active_codec
    from shared.privacy import PrivacyCodec

    threads_env[(MAP_B, 1)] = {
        "score": 2, "lean": "unclear", "finding": "",
        "missing": f"إثبات رقم الهوية {FAKE_NATIONAL_ID}", "closes_with": "user", "search_hint": "",
    }
    codec = PrivacyCodec(enabled=True)
    token = set_active_codec(codec)
    try:
        db = _db()
        points = {p.id: p for p in load_open_points(db, user_id=USER, conversation_id=CONVO, prior_searches=PRIORS)}
    finally:
        reset_active_codec(token)
    t3 = points["T3"]
    assert FAKE_NATIONAL_ID not in t3.title
    assert FAKE_NATIONAL_ID not in t3.missing
    assert db.inserts.get("pii_mappings"), "minted fakes must be persisted before the LLM reads them"
    # Report titles come from prior_searches, already encoded: untouched.
    assert points["R4"].title == "بحث سابق ٤"


def test_passthrough_without_codec(threads_env) -> None:
    points = {p.id: p for p in load_open_points(_db(), user_id=USER, conversation_id=CONVO, prior_searches=PRIORS)}
    assert FAKE_NATIONAL_ID in points["T3"].title


# --------------------------------------------------------------------------- render


def _points() -> list[OpenPoint]:
    return [
        OpenPoint(id="T1", kind="thread", title="خيط <أول>", side="لصالح الموكّل"),
        OpenPoint(
            id="T2", kind="thread", title="خيط ثانٍ", score=3, lean="for", side='لصالح "س"',
            finding="قاعدة عامة", missing="تاريخ الإشعار", closes_with="user", answered_now=True,
        ),
        OpenPoint(
            id="R4", kind="report", title="بحث سابق", score=4, lean="mixed", item_id="rep-4", wi_seq=4,
            finding="المدة ثلاثون يوماً", missing="بدء الحساب", closes_with="search",
            search_hint="احتساب المدة من التبليغ",
        ),
    ]


def test_score_states_match_the_assessor_scale() -> None:
    from agents.memory.search_assessor.models import SCORE_AR

    assert op.SCORE_STATE_AR == SCORE_AR


def test_render_open_points_none_when_empty() -> None:
    assert render_open_points([]) is None
    assert render_open_points(None) is None


def test_render_open_points_block() -> None:
    block = render_open_points(_points())
    assert block is not None
    lines = block.splitlines()
    assert lines[0] == "<open_points>" and lines[-1] == "</open_points>"
    assert '<point id="T1" score="1" state="لم يُبحث" side="لصالح الموكّل">' in block
    assert "<title>خيط &lt;أول&gt;</title>" in block
    # A thread with no row: no empty fields.
    t1 = block.split('<point id="T1"')[1].split("</point>")[0]
    assert "<finding>" not in t1 and "<missing>" not in t1
    assert (
        '<point id="T2" score="3" state="قاعدة عامة فقط" lean="for" '
        'side="لصالح &quot;س&quot;" answered_now="true">'
    ) in block
    assert '<point id="R4" report="WI-4" score="4" state="مُجاب مع أمر واحد غير مؤكد" lean="mixed">' in block
    assert "<search_hint>احتساب المدة من التبليغ</search_hint>" in block
    assert "<closes_with>search</closes_with>" in block


def test_render_focus_verbatim_in_planner_order() -> None:
    focus = render_focus(_points(), ["R4", "T2", "T9", "R4"])
    assert focus == (
        "طلب البحث WI-4: «بحث سابق» — الحالة: مُجاب مع أمر واحد غير مؤكد\n"
        "- الناقص: بدء الحساب\n"
        "- وجهة البحث: احتساب المدة من التبليغ\n"
        "- ما ثبت: المدة ثلاثون يوماً\n"
        "\n"
        'خيط: «خيط ثانٍ» — لصالح "س" — الحالة: قاعدة عامة فقط\n'
        "- الناقص: تاريخ الإشعار\n"
        "- ما ثبت: قاعدة عامة\n"
        "- أجاب المستخدم في رسالته الأخيرة عن سؤال المتابعة الخاص بهذه النقطة."
    )
    # Internal ids never travel downstream.
    assert "T2" not in focus and "R4" not in focus


def test_render_focus_none_when_nothing_chosen() -> None:
    assert render_focus(_points(), []) is None
    assert render_focus(_points(), None) is None
    assert render_focus(_points(), ["T9"]) is None
    assert render_focus([], ["T1"]) is None
