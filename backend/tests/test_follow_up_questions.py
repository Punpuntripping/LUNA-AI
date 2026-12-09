"""«أسئلة المتابعة» — the backend half (.claude/plans/search_assessor_threads.md §15.4).

Pinned:
  * ``SendMessageRequest`` gains ``client_features`` / ``question_answers`` /
    ``skipped_question_ids`` (limits, null bytes, uuids) and the PATCH body
    ``UpdateQuestionsRequest`` refuses anything but ``pending`` — in Arabic;
  * ``question_service.record_answers``: answered (answer + answer_message_id),
    every other OPEN row of the conversation → pending, answered / closed rows,
    other conversations' and other users' rows untouched, unknown ids ignored;
  * the send path: the user message is saved BEFORE the rows change, and the rows
    change BEFORE ``handle_message``; flag off + nothing answered → no DB call; a
    failure never fails the send;
  * the ``follow_up_flags`` ContextVar reaches the pipeline task (and the tasks it
    spawns) and does not stay set on the request's own context;
  * relay of ``follow_up_questions`` / ``follow_up_questions_pending``: allow-listed
    keys, NOT decoded, no token trailing the event, and both persisted at ``done``
    in the same merged metadata patch as ``next_steps``;
  * ``GET`` / ``PATCH /conversations/{id}/questions``: ownership 404, status and
    message_id filters, never ``why_open``, Arabic 422s.

Offline: an in-memory Supabase that really filters. ``asyncio.run`` (CI has no
pytest-asyncio).
"""
from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

import backend.app.api.messages as messages_api
import backend.app.services.message_service as ms
from backend.app.api import conversations as conversations_api
from backend.app.deps import get_current_user, get_supabase
from backend.app.errors import LunaHTTPException, luna_exception_handler
from backend.app.models.requests import QuestionAnswer, SendMessageRequest, UpdateQuestionsRequest
from backend.app.services import question_service as qs
from agents.utils.follow_up_flags import FOLLOW_UP_SHEET_FEATURE, client_has_follow_up_sheet
from shared import quota
from shared.privacy import PrivacyCodec


def _uid() -> str:
    return str(uuid.uuid4())


AUTH_ME, AUTH_OTHER = "auth-me", "auth-other"
ME, OTHER = _uid(), _uid()
CONV, CONV_B, CONV_OTHER = _uid(), _uid(), _uid()
REPLY_1, REPLY_2 = _uid(), _uid()

_REAL_ID = "1029384756"
_FAKE_ID = "1029111111"

_PUBLIC_KEYS = {
    "question_id", "message_id", "text", "kind", "priority",
    "options", "document", "seq", "status", "created_at",
}
_HIDDEN_KEYS = {"why_open", "thread", "answer", "closed_by", "answer_message_id", "user_id"}


# ── an in-memory Supabase that filters ──────────────────────────────────────


class _Query:
    def __init__(self, db: "_DB", table: str) -> None:
        self.db, self.table = db, table
        self.op, self.cols, self.payload = "select", "*", None
        self.filters: list[tuple[str, str, Any]] = []
        self.orders: list[tuple[str, bool]] = []
        self.limit_n: Optional[int] = None
        self.single = False

    # builders
    def select(self, cols: str = "*", *_a: Any, **_k: Any) -> "_Query":
        self.op, self.cols = "select", cols
        return self

    def update(self, payload: dict, **_k: Any) -> "_Query":
        self.op, self.payload = "update", dict(payload)
        return self

    def insert(self, rows: Any, **_k: Any) -> "_Query":
        self.op, self.payload = "insert", rows
        return self

    def delete(self, **_k: Any) -> "_Query":
        self.op = "delete"
        return self

    def eq(self, col: str, val: Any) -> "_Query":
        self.filters.append(("eq", col, val))
        return self

    def in_(self, col: str, vals: Any) -> "_Query":
        self.filters.append(("in", col, list(vals)))
        return self

    def is_(self, col: str, val: Any) -> "_Query":
        self.filters.append(("is", col, None if val == "null" else val))
        return self

    def order(self, col: str, *, desc: bool = False, **_k: Any) -> "_Query":
        self.orders.append((col, desc))
        return self

    def limit(self, n: int) -> "_Query":
        self.limit_n = n
        return self

    def maybe_single(self) -> "_Query":
        self.single = True
        return self

    def __getattr__(self, _name: str):  # lt / gte / … — not used on these paths
        return lambda *a, **k: self

    # evaluation
    def _match(self, row: dict) -> bool:
        for kind, col, val in self.filters:
            have = row.get(col)
            if kind == "eq" and have != val:
                return False
            if kind == "in" and have not in val:
                return False
            if kind == "is" and have is not val:
                return False
        return True

    def execute(self) -> SimpleNamespace:
        self.db.log.append((self.table, self.op))
        if self.table in self.db.fail_tables:
            raise RuntimeError(f"boom on {self.table}")
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            new = self.payload if isinstance(self.payload, list) else [self.payload]
            rows.extend(dict(r) for r in new)
            return SimpleNamespace(data=[dict(r) for r in new])
        matched = [r for r in rows if self._match(r)]
        if self.op == "update":
            self.db.updates.append((self.table, dict(self.payload), list(self.filters)))
            for r in matched:
                r.update(self.payload)
            return SimpleNamespace(data=[dict(r) for r in matched])
        if self.op == "delete":
            for r in matched:
                rows.remove(r)
            return SimpleNamespace(data=[])
        for col, desc in reversed(self.orders):
            matched.sort(key=lambda r: (r.get(col) is None, r.get(col)), reverse=desc)
        if self.limit_n is not None:
            matched = matched[: self.limit_n]
        if self.cols.strip() != "*":
            keep = [c.strip() for c in self.cols.split(",")]
            matched = [{k: r.get(k) for k in keep} for r in matched]
        else:
            matched = [dict(r) for r in matched]
        if self.single:
            return SimpleNamespace(data=matched[0] if matched else None)
        return SimpleNamespace(data=matched)


class _DB:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict]] = {
            "users": [
                {"auth_id": AUTH_ME, "user_id": ME, "deletion_requested_at": None},
                {"auth_id": AUTH_OTHER, "user_id": OTHER, "deletion_requested_at": None},
            ],
            "conversations": [
                {"conversation_id": CONV, "user_id": ME, "deleted_at": None},
                {"conversation_id": CONV_B, "user_id": ME, "deleted_at": None},
                {"conversation_id": CONV_OTHER, "user_id": OTHER, "deleted_at": None},
            ],
            "conversation_questions": [],
            "messages": [],
        }
        self.log: list[tuple[str, str]] = []
        self.updates: list[tuple[str, dict, list]] = []
        self.fail_tables: set[str] = set()

    def table(self, name: str) -> _Query:
        return _Query(self, name)

    # helpers
    def q(self, question_id: str) -> dict:
        return next(r for r in self.tables["conversation_questions"] if r["question_id"] == question_id)

    def question_calls(self) -> list[str]:
        return [op for t, op in self.log if t == "conversation_questions"]


def _question(
    status: str = "open",
    *,
    conversation_id: str = CONV,
    user_id: str = ME,
    message_id: str = REPLY_1,
    seq: int = 1,
    created_at: str = "2026-12-09T10:00:00+00:00",
    **extra: Any,
) -> dict:
    row = {
        "question_id": _uid(),
        "conversation_id": conversation_id,
        "user_id": user_id,
        "message_id": message_id,
        "assessment_item_id": _uid(),
        "text": f"سؤال {seq}",
        "why_open": "لم يذكر المستخدم تاريخ التبليغ",
        "kind": "fork",
        "priority": 3,
        "thread": "T1",
        "options": [{"label": "نعم", "description": "يبدأ الميعاد"}, {"label": "لا", "description": ""}],
        "document": "",
        "seq": seq,
        "status": status,
        "answer": None,
        "answer_message_id": None,
        "closed_by": None,
        "created_at": created_at,
        "updated_at": created_at,
    }
    row.update(extra)
    return row


def _seed(db: _DB, *rows: dict) -> list[dict]:
    db.tables["conversation_questions"].extend(rows)
    return list(rows)


# ── 1. request models ───────────────────────────────────────────────────────


def test_new_send_fields_default_to_none():
    body = SendMessageRequest(content="سؤال")
    assert body.client_features is None
    assert body.question_answers is None
    assert body.skipped_question_ids is None


def test_send_fields_accept_the_contract_payload():
    q1, q2 = _uid(), _uid()
    doc = _uid()
    body = SendMessageRequest(
        content="س: …\nج: نعم",
        client_features=[FOLLOW_UP_SHEET_FEATURE],
        question_answers=[
            {"question_id": q1.upper(), "choice": "نعم", "document_names": ["display only"]},
            {"question_id": q2, "text": "في ١٤٤٦/٣/١", "document_ids": [doc, doc]},
        ],
        skipped_question_ids=[q2, q2.upper()],
    )
    assert body.client_features == ["follow_up_sheet"]
    a1, a2 = body.question_answers
    assert a1 == QuestionAnswer(question_id=q1, choice="نعم")   # canonical uuid, extra key dropped
    assert a2.document_ids == [doc]                             # deduped
    assert body.skipped_question_ids == [q2]                    # canonical + deduped


@pytest.mark.parametrize("bad", [
    {"client_features": ["f"] * 11},
    {"client_features": ["f" * 41]},
    {"client_features": ["follow\x00up"]},
    {"question_answers": [{"question_id": _uid()}] * 11},
    {"question_answers": [{"question_id": "not-a-uuid", "choice": "نعم"}]},
    {"question_answers": [{"question_id": 7, "choice": "نعم"}]},
    {"question_answers": [{"question_id": _uid(), "choice": "x" * 301}]},
    {"question_answers": [{"question_id": _uid(), "text": "x" * 4001}]},
    {"question_answers": [{"question_id": _uid(), "text": "a\x00b"}]},
    {"question_answers": [{"question_id": _uid(), "choice": "a\x00b"}]},
    {"question_answers": [{"question_id": _uid(), "document_ids": [_uid() for _ in range(11)]}]},
    {"question_answers": [{"question_id": _uid(), "document_ids": ["file-1"]}]},
    {"skipped_question_ids": [_uid() for _ in range(31)]},
    {"skipped_question_ids": ["optimistic-123"]},
])
def test_send_fields_refuse_bad_input(bad):
    with pytest.raises(ValidationError):
        SendMessageRequest(content="x", **bad)


def test_send_refusals_read_in_arabic():
    for bad, arabic in [
        ({"question_answers": [{"question_id": "nope"}]}, "معرف السؤال غير صالح"),
        ({"skipped_question_ids": ["nope"]}, "معرف السؤال غير صالح"),
        ({"question_answers": [{"question_id": _uid(), "document_ids": ["x"]}]}, "معرف المستند غير صالح"),
        ({"question_answers": [{"question_id": _uid(), "text": "\x00"}]}, "يحتوي النص على أحرف غير مسموحة"),
        ({"client_features": ["x" * 41]}, "اسم الميزة أطول من المسموح"),
    ]:
        with pytest.raises(ValidationError) as exc:
            SendMessageRequest(content="x", **bad)
        assert arabic in str(exc.value)


def test_limits_at_the_edge_pass():
    SendMessageRequest(
        content="x",
        client_features=["f" * 40] * 10,
        question_answers=[{"question_id": _uid(), "choice": "c" * 300, "text": "t" * 4000,
                           "document_ids": [_uid() for _ in range(10)]} for _ in range(10)],
        skipped_question_ids=[_uid() for _ in range(30)],
    )


def test_update_questions_request():
    q = _uid()
    assert UpdateQuestionsRequest(question_ids=[q, q.upper()], status="pending").question_ids == [q]
    for bad in [
        {"question_ids": [], "status": "pending"},
        {"question_ids": [_uid() for _ in range(51)], "status": "pending"},
        {"question_ids": ["nope"], "status": "pending"},
        {"question_ids": [q], "status": "answered"},
        {"question_ids": [q], "status": "open"},
        {"question_ids": [q]},
    ]:
        with pytest.raises(ValidationError):
            UpdateQuestionsRequest(**bad)
    with pytest.raises(ValidationError) as exc:
        UpdateQuestionsRequest(question_ids=[q], status="closed")
    assert "حالة السؤال غير صالحة" in str(exc.value)


# ── 2. question_service ─────────────────────────────────────────────────────


def _world(db: _DB) -> dict[str, dict]:
    """One of every case record_answers must respect."""
    rows = {
        "open_a": _question("open", seq=1),
        "open_b": _question("open", seq=2),
        "open_c": _question("open", seq=3),
        "pending": _question("pending", seq=4),
        "answered": _question("answered", seq=5, answer={"choice": "قديم", "text": None, "document_ids": []},
                              answer_message_id="old-msg"),
        "closed": _question("closed", seq=6, closed_by="search:x"),
        "other_conv": _question("open", conversation_id=CONV_B),
        "other_user": _question("open", user_id=OTHER),
    }
    _seed(db, *rows.values())
    return rows


def test_record_answers_transitions():
    db = _DB()
    w = _world(db)
    msg = _uid()
    before = {k: dict(v) for k, v in w.items()}
    doc = _uid()

    result = qs.record_answers(
        db,
        conversation_id=CONV,
        user_id=ME,
        answer_message_id=msg,
        answers=[
            QuestionAnswer(question_id=w["open_a"]["question_id"], choice="نعم"),
            {"question_id": w["pending"]["question_id"], "text": "  بعد الحكم  ", "document_ids": [doc]},
            {"question_id": w["answered"]["question_id"], "choice": "جديد"},
            {"question_id": w["closed"]["question_id"], "choice": "جديد"},
            {"question_id": w["other_conv"]["question_id"], "choice": "جديد"},
            {"question_id": w["other_user"]["question_id"], "choice": "جديد"},
            {"question_id": _uid(), "choice": "لا يوجد"},
        ],
        skipped_question_ids=[w["open_b"]["question_id"], w["closed"]["question_id"], _uid()],
        attached_ids=[doc],
    )

    assert result == {"answered": 2, "pending": 2}
    # answered — from open, and later from the pill (pending)
    a = db.q(w["open_a"]["question_id"])
    assert a["status"] == "answered"
    assert a["answer"] == {"choice": "نعم", "text": None, "document_ids": []}
    assert a["answer_message_id"] == msg
    p = db.q(w["pending"]["question_id"])
    assert p["status"] == "answered"
    assert p["answer"] == {"choice": None, "text": "بعد الحكم", "document_ids": [doc]}
    assert p["answer_message_id"] == msg
    # skipped → pending; the one the user moved past → pending too
    assert db.q(w["open_b"]["question_id"])["status"] == "pending"
    assert db.q(w["open_c"]["question_id"])["status"] == "pending"
    for key in ("open_a", "pending", "open_b", "open_c"):
        assert db.q(w[key]["question_id"])["updated_at"] != before[key]["updated_at"]
    # untouched: answered, closed, other conversation, other user
    for key in ("answered", "closed", "other_conv", "other_user"):
        assert db.q(w[key]["question_id"]) == before[key], key


def test_answer_documents_are_only_the_ones_this_message_linked():
    """``document_ids`` come from the client: only ids the send actually linked
    (owned by the sender) are stored on the answer (security review, low)."""
    db = _DB()
    w = _world(db)
    linked, foreign = _uid(), _uid()
    qs.record_answers(
        db, conversation_id=CONV, user_id=ME, answer_message_id=_uid(),
        answers=[
            {"question_id": w["open_a"]["question_id"], "document_ids": [linked, foreign]},
            {"question_id": w["open_b"]["question_id"], "document_ids": [foreign]},
        ],
        attached_ids=[linked],
    )
    assert db.q(w["open_a"]["question_id"])["answer"]["document_ids"] == [linked]
    # nothing left once the foreign id goes → an empty answer = a skip
    assert db.q(w["open_b"]["question_id"])["status"] == "pending"


def test_any_message_parks_the_open_questions():
    """No answers, no skips (the user typed something else): open → pending only."""
    db = _DB()
    w = _world(db)
    before = {k: dict(v) for k, v in w.items()}
    assert qs.record_answers(db, conversation_id=CONV, user_id=ME, answer_message_id=_uid()) == {
        "answered": 0, "pending": 3,
    }
    for key in ("open_a", "open_b", "open_c"):
        assert db.q(w[key]["question_id"])["status"] == "pending"
    for key in ("pending", "answered", "closed", "other_conv", "other_user"):
        assert db.q(w[key]["question_id"]) == before[key], key


def test_an_empty_answer_is_a_skip_and_an_answer_beats_a_skip():
    db = _DB()
    w = _world(db)
    msg = _uid()
    qs.record_answers(
        db, conversation_id=CONV, user_id=ME, answer_message_id=msg,
        answers=[
            {"question_id": w["open_a"]["question_id"], "choice": "  ", "text": "", "document_ids": []},
            {"question_id": w["open_b"]["question_id"], "choice": "نعم"},
            {"question_id": w["open_b"]["question_id"], "choice": "لا"},   # duplicate: first wins
        ],
        skipped_question_ids=[w["open_b"]["question_id"]],
    )
    assert db.q(w["open_a"]["question_id"])["status"] == "pending"
    assert db.q(w["open_a"]["question_id"])["answer"] is None
    b = db.q(w["open_b"]["question_id"])
    assert (b["status"], b["answer"]["choice"]) == ("answered", "نعم")


def test_list_questions_filters_orders_and_hides_internal_columns():
    db = _DB()
    late = _question("open", seq=1, message_id=REPLY_2, created_at="2026-12-09T12:00:00+00:00")
    early_2 = _question("pending", seq=2)
    early_1 = _question("open", seq=1)
    answered = _question("answered", seq=3)
    _seed(db, late, early_2, early_1, answered,
          _question("open", conversation_id=CONV_B), _question("open", user_id=OTHER))

    rows = qs.list_questions(db, conversation_id=CONV, user_id=ME)
    assert [r["question_id"] for r in rows] == [
        early_1["question_id"], early_2["question_id"], late["question_id"],
    ]
    assert all(set(r) == _PUBLIC_KEYS for r in rows)
    assert rows[0]["options"] == [{"label": "نعم", "description": "يبدأ الميعاد"},
                                  {"label": "لا", "description": ""}]

    only_reply_2 = qs.list_questions(db, conversation_id=CONV, user_id=ME, message_id=REPLY_2)
    assert [r["question_id"] for r in only_reply_2] == [late["question_id"]]

    done = qs.list_questions(db, conversation_id=CONV, user_id=ME, statuses=["answered", "closed"])
    assert [r["question_id"] for r in done] == [answered["question_id"]]


def test_list_questions_selects_only_public_columns_and_caps():
    db = _DB()
    _seed(db, *[_question("open", seq=i) for i in range(1, 121)])
    seen: list[str] = []
    real_table = db.table

    def spy(name: str) -> _Query:
        query = real_table(name)
        real_select = query.select

        def select(cols: str = "*", *a: Any, **k: Any) -> _Query:
            seen.append(cols)
            return real_select(cols, *a, **k)
        query.select = select  # type: ignore[method-assign]
        return query

    db.table = spy  # type: ignore[method-assign]
    rows = qs.list_questions(db, conversation_id=CONV, user_id=ME)
    assert len(rows) == qs.MAX_LIST == 100
    assert seen == [qs.PUBLIC_COLUMNS]
    assert not _HIDDEN_KEYS & {c.strip() for c in qs.PUBLIC_COLUMNS.split(",")}


def test_list_questions_failure_is_an_arabic_500():
    db = _DB()
    db.fail_tables.add("conversation_questions")
    with pytest.raises(LunaHTTPException) as exc:
        qs.list_questions(db, conversation_id=CONV, user_id=ME)
    assert exc.value.status_code == 500
    assert exc.value.detail == "تعذّر جلب أسئلة المتابعة"


def test_mark_pending_only_moves_open_rows():
    db = _DB()
    w = _world(db)
    before = {k: dict(v) for k, v in w.items()}
    ids = [w[k]["question_id"] for k in w] + [_uid()]
    assert qs.mark_pending(db, conversation_id=CONV, user_id=ME, question_ids=ids) == 3
    for key in ("open_a", "open_b", "open_c"):
        assert db.q(w[key]["question_id"])["status"] == "pending"
    for key in ("pending", "answered", "closed", "other_conv", "other_user"):
        assert db.q(w[key]["question_id"]) == before[key], key
    assert qs.mark_pending(db, conversation_id=CONV, user_id=ME, question_ids=[]) == 0


# ── 3. the send path ────────────────────────────────────────────────────────


@pytest.fixture
def send_env(monkeypatch):
    """The real ``send_message_stream`` on the fake DB, with a scripted pipeline."""
    ms._active_runs.clear()
    db = _DB()

    async def _allowed(*_a: Any, **_k: Any) -> None:
        return None

    def _insert_turn_rows(supabase, user_msg_id, assistant_msg_id, conversation_id, content, t1, t2):
        db.log.append(("turn", "saved"))
        db.tables["messages"].extend([
            {"message_id": user_msg_id, "conversation_id": conversation_id, "role": "user",
             "content": content, "metadata": {}},
            {"message_id": assistant_msg_id, "conversation_id": conversation_id, "role": "assistant",
             "content": "", "metadata": {"keep": 1}},
        ])

    codec = PrivacyCodec(real_to_fake={_REAL_ID: _FAKE_ID}, fake_to_real={_FAKE_ID: _REAL_ID}, enabled=True)
    monkeypatch.setattr(quota, "check", _allowed)
    monkeypatch.setattr(ms, "_insert_turn_rows", _insert_turn_rows)
    monkeypatch.setattr(ms, "write_audit_log", lambda *a, **k: None)
    monkeypatch.setattr(ms, "build_turn_codec", lambda *a, **k: codec)
    monkeypatch.setattr(ms, "follow_up_questions_enabled", lambda _uid: False)
    yield db
    ms._active_runs.clear()


def _script(db: _DB, events: list[dict], seen: Optional[dict] = None):
    async def fake_handle_message(**kw: Any):
        db.log.append(("pipeline", "start"))
        if seen is not None:
            seen.update(kw)
            seen["sheet_in_pipeline"] = client_has_follow_up_sheet()

            async def child() -> bool:
                return client_has_follow_up_sheet()
            seen["sheet_in_child_task"] = await asyncio.create_task(child())
        for ev in events:
            yield ev
    return fake_handle_message


def _drain(db: _DB, after: Optional[dict] = None, **send: Any) -> list[tuple[str, dict]]:
    async def _connected() -> bool:
        return False

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None)),
                              is_disconnected=_connected)

    async def _run() -> list[str]:
        chunks = [chunk async for chunk in ms.send_message_stream(
            db, user_id=ME, conversation_id=CONV,
            conv={"conversation_id": CONV, "case_id": None, "message_count": 2},
            content="س: متى بلغت بالحكم؟\nج: أمس", request=request, attachment_ids=None, **send,
        )]
        if after is not None:
            after["sheet_after_stream"] = client_has_follow_up_sheet()
        return chunks

    out: list[tuple[str, dict]] = []
    for chunk in asyncio.run(_run()):
        lines = dict(line.split(": ", 1) for line in chunk.strip().splitlines() if ": " in line)
        out.append((lines.get("event", ""), json.loads(lines.get("data", "{}"))))
    return out


_DONE = {"type": "done", "usage": {}}


def test_message_saved_before_rows_change_and_rows_change_before_the_ai_call(monkeypatch, send_env):
    db = send_env
    w = _world(db)
    monkeypatch.setattr(ms, "handle_message", _script(db, [{"type": "token", "text": "تمام."}, _DONE]))
    events = _drain(
        db,
        question_answers=[QuestionAnswer(question_id=w["open_a"]["question_id"], text="أمس")],
        skipped_question_ids=[w["open_b"]["question_id"]],
    )

    order = [entry for entry in db.log if entry[0] in ("turn", "conversation_questions", "pipeline")]
    assert order[0] == ("turn", "saved")
    assert order[-1] == ("pipeline", "start")
    assert {e for e in order[1:-1]} == {("conversation_questions", "update")}

    user_message_id = dict(events)["message_start"]["user_message_id"]
    a = db.q(w["open_a"]["question_id"])
    assert (a["status"], a["answer_message_id"]) == ("answered", user_message_id)
    assert a["answer"] == {"choice": None, "text": "أمس", "document_ids": []}
    assert db.q(w["open_b"]["question_id"])["status"] == "pending"
    assert db.q(w["open_c"]["question_id"])["status"] == "pending"
    assert db.q(w["other_conv"]["question_id"])["status"] == "open"
    assert "done" in [n for n, _ in events]


def test_flag_off_and_nothing_answered_makes_no_db_call(monkeypatch, send_env):
    db = send_env
    w = _world(db)
    monkeypatch.setattr(ms, "handle_message", _script(db, [_DONE]))
    _drain(db)
    assert db.question_calls() == []
    assert db.q(w["open_a"]["question_id"])["status"] == "open"


def test_flag_on_parks_open_questions_on_a_typed_message(monkeypatch, send_env):
    db = send_env
    w = _world(db)
    monkeypatch.setattr(ms, "follow_up_questions_enabled", lambda _uid: True)
    monkeypatch.setattr(ms, "handle_message", _script(db, [_DONE]))
    _drain(db)
    assert db.question_calls() == ["update"]
    for key in ("open_a", "open_b", "open_c"):
        assert db.q(w[key]["question_id"])["status"] == "pending"
    assert db.q(w["answered"]["question_id"])["status"] == "answered"


def test_answers_are_recorded_even_with_the_flag_off(monkeypatch, send_env):
    db = send_env
    w = _world(db)
    monkeypatch.setattr(ms, "handle_message", _script(db, [_DONE]))
    _drain(db, question_answers=[{"question_id": w["open_a"]["question_id"], "choice": "نعم"}])
    assert db.q(w["open_a"]["question_id"])["status"] == "answered"


def test_a_failing_question_store_never_fails_the_send(monkeypatch, send_env):
    db = send_env
    db.fail_tables.add("conversation_questions")
    monkeypatch.setattr(ms, "follow_up_questions_enabled", lambda _uid: True)
    monkeypatch.setattr(ms, "handle_message", _script(db, [{"type": "token", "text": "تمام."}, _DONE]))
    events = _drain(db, skipped_question_ids=[_uid()])
    names = [n for n, _ in events]
    assert "error" not in names
    assert names[0] == "message_start" and "done" in names
    assert ("pipeline", "start") in db.log


@pytest.mark.parametrize("features, expected", [
    ([FOLLOW_UP_SHEET_FEATURE], True),
    (["something_else", FOLLOW_UP_SHEET_FEATURE], True),
    (["something_else"], False),
    (None, False),
])
def test_the_client_feature_reaches_the_pipeline_task(monkeypatch, send_env, features, expected):
    db = send_env
    seen: dict[str, Any] = {}
    after: dict[str, Any] = {}
    monkeypatch.setattr(ms, "handle_message", _script(db, [_DONE], seen))
    _drain(db, after, client_features=features)
    assert seen["sheet_in_pipeline"] is expected
    assert seen["sheet_in_child_task"] is expected      # inherited by what the pipeline spawns
    assert after["sheet_after_stream"] is False          # not left on the request's context
    # the orchestrator call itself is unchanged (no new kwargs)
    assert not {"client_features", "question_answers", "skipped_question_ids"} & set(seen)


def _q_event(**over: Any) -> dict:
    q = {
        "question_id": _uid(),
        "message_id": "set-below",
        "text": f"هل بلغت بالحكم رقم {_FAKE_ID}؟",
        "kind": "fork",
        "priority": 3,
        "options": [{"label": "نعم", "description": "يبدأ الميعاد"}],
        "document": "",
        "seq": 1,
        "status": "open",
        "created_at": "2026-12-09T10:00:00+00:00",
        "why_open": "سرّي",
        "thread": "T2",
        "answer": None,
        "closed_by": None,
    }
    q.update(over)
    return q


def _messages_metadata(db: _DB, assistant_id: str) -> dict:
    return next(r for r in db.tables["messages"] if r["message_id"] == assistant_id)["metadata"]


def test_follow_up_questions_are_relayed_and_persisted(monkeypatch, send_env):
    db = send_env
    q1 = _q_event(seq=1)
    q2 = _q_event(seq=2, kind="document", document="صك الحكم", options=[], priority=2)
    holder: dict[str, Any] = {}

    async def fake_handle_message(**kw: Any):
        holder["assistant"] = kw["assistant_message_id"]
        for q in (q1, q2):
            q["message_id"] = kw["assistant_message_id"]
        # A digit run at the end of the bubble is held back by the stream
        # decoder — it must be flushed BEFORE the questions event.
        yield {"type": "token", "text": "الخلاصة: راجع الحكم 10"}
        yield {"type": "follow_up_questions", "message_id": kw["assistant_message_id"],
               "questions": [q1, {"question_id": "", "text": "بلا معرف"}, {"text": "x"}, "junk", q2]}
        yield {"type": "next_steps", "items": [{"kind": "apply", "label": "طبّق", "prompt": "طبّق الحكم"}]}
        yield _DONE

    monkeypatch.setattr(ms, "handle_message", fake_handle_message)
    events = _drain(db)
    names = [n for n, _ in events]

    i = names.index("follow_up_questions")
    assert "token" not in names[i:]
    assert "".join(d["text"] for n, d in events if n == "token") == "الخلاصة: راجع الحكم 10"
    assert names.index("next_steps") > i

    payload = events[i][1]
    assert payload["message_id"] == holder["assistant"]
    assert [q["question_id"] for q in payload["questions"]] == [q1["question_id"], q2["question_id"]]
    for q in payload["questions"]:
        assert set(q) == _PUBLIC_KEYS
    # REAL already — never decoded (a fake-looking digit run stays as stored).
    assert payload["questions"][0]["text"] == q1["text"]
    assert payload["questions"][1]["document"] == "صك الحكم"

    meta = _messages_metadata(db, holder["assistant"])
    assert meta["keep"] == 1                                         # read-merge kept the row's keys
    assert meta["next_steps"][0]["label"] == "طبّق"                  # same patch as next_steps
    assert meta["follow_up_questions"] == [
        {"question_id": q1["question_id"], "text": q1["text"]},
        {"question_id": q2["question_id"], "text": q2["text"]},
    ]
    assert "follow_up_questions_pending" not in meta
    message_updates = [u for t, u, _ in db.updates if t == "messages"]
    assert len(message_updates) == 1                                 # ONE write at done


def test_the_late_path_relays_pending_and_persists_the_flag(monkeypatch, send_env):
    db = send_env
    holder: dict[str, Any] = {}

    async def fake_handle_message(**kw: Any):
        holder["assistant"] = kw["assistant_message_id"]
        yield {"type": "token", "text": "الخلاصة 12"}
        yield {"type": "follow_up_questions_pending", "message_id": kw["assistant_message_id"]}
        yield _DONE

    monkeypatch.setattr(ms, "handle_message", fake_handle_message)
    events = _drain(db)
    names = [n for n, _ in events]
    i = names.index("follow_up_questions_pending")
    assert "token" not in names[i:]
    assert events[i][1] == {"message_id": holder["assistant"]}
    meta = _messages_metadata(db, holder["assistant"])
    assert meta["follow_up_questions_pending"] is True
    assert "follow_up_questions" not in meta


def test_no_usable_questions_means_no_event_and_no_metadata(monkeypatch, send_env):
    db = send_env
    holder: dict[str, Any] = {}

    async def fake_handle_message(**kw: Any):
        holder["assistant"] = kw["assistant_message_id"]
        yield {"type": "token", "text": "الخلاصة."}
        yield {"type": "follow_up_questions", "message_id": kw["assistant_message_id"], "questions": []}
        yield {"type": "follow_up_questions", "questions": [{"question_id": "q", "text": "  "}]}
        yield _DONE

    monkeypatch.setattr(ms, "handle_message", fake_handle_message)
    events = _drain(db)
    assert "follow_up_questions" not in [n for n, _ in events]
    assert "follow_up_questions" not in _messages_metadata(db, holder["assistant"])


def test_a_missing_message_id_falls_back_to_this_reply(monkeypatch, send_env):
    db = send_env
    holder: dict[str, Any] = {}

    async def fake_handle_message(**kw: Any):
        holder["assistant"] = kw["assistant_message_id"]
        yield {"type": "follow_up_questions", "questions": [_q_event()]}
        yield {"type": "follow_up_questions_pending"}
        yield _DONE

    monkeypatch.setattr(ms, "handle_message", fake_handle_message)
    events = dict(_drain(db))
    assert events["follow_up_questions"]["message_id"] == holder["assistant"]
    assert events["follow_up_questions_pending"]["message_id"] == holder["assistant"]


def test_the_messages_route_hands_the_new_fields_to_the_stream(monkeypatch):
    seen: dict[str, Any] = {}

    async def fake_run_db(fn, *a, **k):
        return ME if fn is messages_api.get_user_id else {"conversation_id": CONV}

    def fake_stream(_supabase, **kw):
        seen.update(kw)

        async def gen():
            yield ""
        return gen()

    monkeypatch.setattr(messages_api, "run_db", fake_run_db)
    monkeypatch.setattr(messages_api.message_service, "send_message_stream", fake_stream)
    q = _uid()
    body = SendMessageRequest(
        content="س/ج", client_features=[FOLLOW_UP_SHEET_FEATURE],
        question_answers=[{"question_id": q, "choice": "نعم"}], skipped_question_ids=[_uid()],
    )
    asyncio.run(messages_api.send_message(
        CONV, body, SimpleNamespace(), user=SimpleNamespace(auth_id=AUTH_ME), supabase=object(),
    ))
    assert seen["client_features"] == [FOLLOW_UP_SHEET_FEATURE]
    assert seen["question_answers"] == body.question_answers
    assert seen["skipped_question_ids"] == body.skipped_question_ids

    seen.clear()
    asyncio.run(messages_api.send_message(
        CONV, SendMessageRequest(content="سؤال"), SimpleNamespace(),
        user=SimpleNamespace(auth_id=AUTH_ME), supabase=object(),
    ))
    assert seen["client_features"] is None
    assert seen["question_answers"] is None
    assert seen["skipped_question_ids"] is None


# ── 4. GET / PATCH /conversations/{id}/questions ────────────────────────────


def _client(db: _DB, auth_id: str = AUTH_ME) -> TestClient:
    app = FastAPI()
    app.include_router(conversations_api.router, prefix="/api/v1/conversations")
    app.add_exception_handler(LunaHTTPException, luna_exception_handler)
    app.dependency_overrides[get_supabase] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(auth_id=auth_id)
    return TestClient(app)


def _url(conversation_id: str = CONV) -> str:
    return f"/api/v1/conversations/{conversation_id}/questions"


def test_get_defaults_to_open_and_pending_and_never_returns_internal_columns():
    db = _DB()
    w = _world(db)
    res = _client(db).get(_url())
    assert res.status_code == 200
    rows = res.json()["questions"]
    assert {r["question_id"] for r in rows} == {
        w[k]["question_id"] for k in ("open_a", "open_b", "open_c", "pending")
    }
    for r in rows:
        assert set(r) == _PUBLIC_KEYS
    assert "why_open" not in res.text and "لم يذكر المستخدم" not in res.text


def test_get_status_and_message_id_filters():
    db = _DB()
    w = _world(db)
    other_reply = _question("open", seq=9, message_id=REPLY_2)
    _seed(db, other_reply)
    client = _client(db)

    res = client.get(_url(), params={"status": "answered,closed"})
    assert {r["question_id"] for r in res.json()["questions"]} == {
        w["answered"]["question_id"], w["closed"]["question_id"],
    }
    res = client.get(_url(), params={"status": " pending ,pending"})
    assert [r["question_id"] for r in res.json()["questions"]] == [w["pending"]["question_id"]]
    res = client.get(_url(), params={"message_id": REPLY_2.upper()})
    assert [r["question_id"] for r in res.json()["questions"]] == [other_reply["question_id"]]


@pytest.mark.parametrize("params, arabic", [
    ({"status": "open,asked"}, "حالة السؤال غير صالحة"),
    ({"status": "OPEN"}, "حالة السؤال غير صالحة"),
    ({"status": "x" * 500}, "حالة السؤال غير صالحة"),
    ({"message_id": "optimistic-1"}, "معرف الرسالة غير صالح"),
])
def test_get_refusals_are_arabic_422s(params, arabic):
    res = _client(_DB()).get(_url(), params=params)
    assert res.status_code == 422
    body = res.json()
    assert body["detail"] == arabic
    assert body["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("conversation_id", [CONV_OTHER, _uid(), "not-a-uuid"])
def test_get_on_a_conversation_that_is_not_yours_is_the_usual_404(conversation_id):
    db = _DB()
    _seed(db, _question("open", conversation_id=CONV_OTHER, user_id=OTHER))
    res = _client(db).get(_url(conversation_id))
    assert res.status_code == 404
    assert res.json()["detail"] == "المحادثة غير موجودة"
    assert res.json()["error"]["code"] == "CONV_NOT_FOUND"
    assert db.question_calls() == []


def test_patch_parks_only_open_rows_of_this_conversation():
    db = _DB()
    w = _world(db)
    before = {k: dict(v) for k, v in w.items()}
    ids = [w[k]["question_id"] for k in ("open_a", "pending", "answered", "closed", "other_conv", "other_user")]
    res = _client(db).patch(_url(), json={"question_ids": ids + [_uid()], "status": "pending"})
    assert res.status_code == 200
    assert res.json() == {"updated": 1}
    assert db.q(w["open_a"]["question_id"])["status"] == "pending"
    for key in ("open_b", "open_c", "pending", "answered", "closed", "other_conv", "other_user"):
        assert db.q(w[key]["question_id"]) == before[key], key


def test_patch_on_another_users_conversation_is_404_and_changes_nothing():
    db = _DB()
    theirs = _seed(db, _question("open", conversation_id=CONV_OTHER, user_id=OTHER))[0]
    res = _client(db).patch(_url(CONV_OTHER), json={"question_ids": [theirs["question_id"]], "status": "pending"})
    assert res.status_code == 404
    assert res.json()["detail"] == "المحادثة غير موجودة"
    assert db.q(theirs["question_id"])["status"] == "open"
    assert db.question_calls() == []


@pytest.mark.parametrize("body, arabic", [
    ({"question_ids": [_uid()], "status": "answered"}, "حالة السؤال غير صالحة"),
    ({"question_ids": ["nope"], "status": "pending"}, "معرف السؤال غير صالح"),
])
def test_patch_refusals_are_422_in_arabic(body, arabic):
    db = _DB()
    res = _client(db).patch(_url(), json=body)
    assert res.status_code == 422
    assert arabic in json.dumps(res.json(), ensure_ascii=False)
    assert db.question_calls() == []
