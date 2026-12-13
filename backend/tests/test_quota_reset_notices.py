"""«تجدّد رصيدك» app push (migration 249, owner request 2026-12-13).

Covers: the binding-window rule (shared.quota.spent_ord_window), recording a
block (remember_block), the 5-minute job (run_due_notices) — came back, still
blocked, locked, back → one push, no app, race, prune — and the fixed,
content-free message. No network: Supabase is a fake, Expo an
httpx.MockTransport, the quota read a stub. Sync tests (CI has no
pytest-asyncio).
"""
from __future__ import annotations

import asyncio
import inspect
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Optional

import httpx
import pytest

from backend.app.services import app_push_service
from backend.app.services import quota_reset_notice_service as svc
from shared import quota

USER_A = "aaaaaaaa-0000-0000-0000-000000000001"
USER_B = "bbbbbbbb-0000-0000-0000-000000000002"
TOK_A = "ExponentPushToken[aaaaaaaaaaaaaaaaaaaaaa]"
NOW = datetime.now(timezone.utc)


def _run(coro):
    return asyncio.run(coro)


def _ts(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    return value


# ---------------------------------------------------------------------------
# Fake Supabase — just the builder calls the service makes
# ---------------------------------------------------------------------------


class _Result:
    def __init__(self, data: Any) -> None:
        self.data = data


class _Query:
    def __init__(self, db: "FakeDB", table: str) -> None:
        self.db, self.table = db, table
        self.op: Optional[str] = None
        self.payload: Any = None
        self.on_conflict = ""
        self.conds: list[tuple[str, str, Any]] = []
        self.order_col: Optional[str] = None
        self.limit_n: Optional[int] = None

    def select(self, *cols: str) -> "_Query":
        self.op = "select"
        self.db.selects.append((self.table, ",".join(cols)))
        return self

    def upsert(self, payload: dict, on_conflict: str = "") -> "_Query":
        self.op, self.payload, self.on_conflict = "upsert", payload, on_conflict
        return self

    def update(self, payload: dict) -> "_Query":
        self.op, self.payload = "update", payload
        return self

    def delete(self) -> "_Query":
        self.op = "delete"
        return self

    def _c(self, kind: str, col: str, val: Any) -> "_Query":
        self.conds.append((kind, col, val))
        return self

    def eq(self, col, val):  return self._c("eq", col, val)
    def gt(self, col, val):  return self._c("gt", col, val)
    def lt(self, col, val):  return self._c("lt", col, val)
    def lte(self, col, val): return self._c("lte", col, val)
    def is_(self, col, val): return self._c("is", col, val)
    def in_(self, col, vals): return self._c("in", col, set(vals))

    def order(self, col: str, **_kw: Any) -> "_Query":
        self.order_col = col
        return self

    def limit(self, n: int) -> "_Query":
        self.limit_n = n
        return self

    def _match(self, row: dict) -> bool:
        for kind, col, val in self.conds:
            # messages → conversations!inner(user_id): the fake keeps the owner on the row.
            have = row.get("owner") if col == "conversations.user_id" else row.get(col)
            if kind == "eq" and _ts(have) != _ts(val):
                return False
            if kind == "is" and not (val == "null" and have is None):
                return False
            if kind == "in" and have not in val:
                return False
            if kind in ("gt", "lt", "lte"):
                if have is None:
                    return False
                a, b = _ts(have), _ts(val)
                if kind == "gt" and not a > b:
                    return False
                if kind == "lt" and not a < b:
                    return False
                if kind == "lte" and not a <= b:
                    return False
        return True

    def execute(self) -> _Result:
        self.db.calls.append((self.table, self.op))
        if self.db.broken:
            raise RuntimeError("db down")
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "select":
            hits = [dict(r) for r in rows if self._match(r)]
            if self.order_col:
                hits.sort(key=lambda r: _ts(r[self.order_col]))
            return _Result(hits[: self.limit_n] if self.limit_n is not None else hits)
        if self.op == "upsert":
            key = self.on_conflict
            for r in rows:
                if r.get(key) == self.payload[key]:
                    r.update(self.payload)
                    return _Result([dict(r)])
            rows.append(dict(self.payload))
            return _Result([dict(self.payload)])
        if self.op == "update":
            hits = [r for r in rows if self._match(r)]
            for r in hits:
                r.update(self.payload)
            return _Result([dict(r) for r in hits])
        if self.op == "delete":
            hits = [r for r in rows if self._match(r)]
            self.db.tables[self.table] = [r for r in rows if not self._match(r)]
            return _Result([dict(r) for r in hits])
        raise AssertionError(self.op)


class FakeDB:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict]] = {svc.TABLE: [], "messages": [], app_push_service.TABLE: []}
        self.calls: list[tuple[str, Optional[str]]] = []
        self.selects: list[tuple[str, str]] = []
        self.broken = False

    def table(self, name: str) -> _Query:
        return _Query(self, name)

    @property
    def notices(self) -> list[dict]:
        return self.tables[svc.TABLE]

    def notice(self, user_id: str = USER_A) -> Optional[dict]:
        return next((r for r in self.notices if r["user_id"] == user_id), None)


def _notice(user_id: str = USER_A, *, blocked_ago: timedelta = timedelta(hours=5, minutes=1),
            due_ago: timedelta = timedelta(minutes=1), period: str = "session",
            notified_at: Optional[str] = None) -> dict:
    return {
        "user_id": user_id,
        "period": period,
        "blocked_at": (NOW - blocked_ago).isoformat(),
        "next_check_at": (NOW - due_ago).isoformat(),
        "notified_at": notified_at,
    }


def _token_row(user_id: str = USER_A, token: str = TOK_A) -> dict:
    return {"id": f"row-{token[-6:-1]}", "user_id": user_id, "token": token,
            "platform": "android", "failure_count": 0,
            "created_at": "2026-12-13T15:21:32+00:00", "last_success_at": None}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _settings(enabled: bool = True, users: Optional[str] = None, expo: bool = True):
    return SimpleNamespace(
        QUOTA_RESET_PUSH_ENABLED=enabled, QUOTA_RESET_PUSH_USERS=users,
        EXPO_PUSH_ENABLED=expo, EXPO_ACCESS_TOKEN=None,
    )


@pytest.fixture
def flags(monkeypatch: pytest.MonkeyPatch):
    """flags(enabled=..., users=..., expo=...) — both modules read the same settings."""
    def _set(**kw: Any) -> None:
        s = _settings(**kw)
        monkeypatch.setattr(svc, "get_settings", lambda: s)
        monkeypatch.setattr(app_push_service, "get_settings", lambda: s)
    _set()
    return _set


@pytest.fixture
def expo(monkeypatch: pytest.MonkeyPatch):
    state = SimpleNamespace(requests=[])

    def handler(request: httpx.Request) -> httpx.Response:
        messages = json.loads(request.content.decode("utf-8"))
        state.requests.append(messages)
        return httpx.Response(200, json={"data": [{"status": "ok", "id": f"t-{i}"} for i, _ in enumerate(messages)]})

    monkeypatch.setattr(
        app_push_service, "_new_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return state


@pytest.fixture
def standing(monkeypatch: pytest.MonkeyPatch):
    """standing.value = OrdStanding the quota read returns (default: points back)."""
    box = SimpleNamespace(value=quota.OrdStanding(locked=False), calls=[])

    async def _fake(_supabase: Any, user_id: str) -> quota.OrdStanding:
        box.calls.append(user_id)
        return box.value

    monkeypatch.setattr(svc.quota, "ord_standing", _fake)
    return box


# ---------------------------------------------------------------------------
# The binding window — same rule as quota.check()
# ---------------------------------------------------------------------------


def _st(**kw: Any) -> dict:
    base = {
        "points_session": 20, "session_cost": 0.0, "session_oldest": None,
        "points_weekly": 100, "weekly_cost": 0.0, "weekly_oldest": None,
        "points_monthly": None, "monthly_cost": 0.0, "monthly_oldest": None,
    }
    base.update(kw)
    return base


def test_no_window_spent_means_points_left() -> None:
    assert quota.spent_ord_window(_st(session_cost=0.19, weekly_cost=0.5)) is None


def test_spent_session_is_reported_with_its_reset() -> None:
    anchor = NOW - timedelta(hours=1)
    period, resets = quota.spent_ord_window(_st(session_cost=0.20, session_oldest=anchor.isoformat()))
    assert period == "session"
    assert resets == anchor + timedelta(seconds=quota.SESSION_WINDOW_S)


def test_two_spent_windows_report_the_one_that_clears_last() -> None:
    st = _st(session_cost=0.25, session_oldest=(NOW - timedelta(hours=1)).isoformat(),
             weekly_cost=1.0, weekly_oldest=(NOW - timedelta(days=2)).isoformat())
    period, resets = quota.spent_ord_window(st)
    assert period == "weekly"
    assert resets > NOW + timedelta(days=4)


def test_free_plan_has_only_the_30_day_window() -> None:
    st = _st(points_session=None, points_weekly=None, points_monthly=5,
             session_cost=9.0, weekly_cost=9.0, monthly_cost=0.05,
             monthly_oldest=(NOW - timedelta(days=10)).isoformat())
    assert quota.spent_ord_window(st)[0] == "monthly"
    assert quota.spent_ord_window({**st, "monthly_cost": 0.01}) is None


# ---------------------------------------------------------------------------
# remember_block
# ---------------------------------------------------------------------------


def test_block_is_remembered_with_its_reset(flags) -> None:
    db = FakeDB()
    resets = NOW + timedelta(hours=3)
    _run(svc.remember_block(db, user_id=USER_A, period="session", resets_at=resets))
    row = db.notice()
    assert row["period"] == "session" and row["notified_at"] is None
    assert _ts(row["next_check_at"]) == resets
    assert abs(_ts(row["blocked_at"]) - NOW) < timedelta(minutes=1)


def test_a_new_block_reopens_an_answered_row(flags) -> None:
    db = FakeDB()
    db.notices.append(_notice(notified_at=NOW.isoformat(), period="session"))
    _run(svc.remember_block(db, user_id=USER_A, period="weekly", resets_at=NOW + timedelta(days=2)))
    assert len(db.notices) == 1
    row = db.notice()
    assert row["period"] == "weekly" and row["notified_at"] is None


def test_flag_off_or_not_on_the_allowlist_records_nothing(flags) -> None:
    db = FakeDB()
    flags(enabled=False)
    _run(svc.remember_block(db, user_id=USER_A, period="session", resets_at=NOW))
    flags(enabled=True, users=USER_B)
    _run(svc.remember_block(db, user_id=USER_A, period="session", resets_at=NOW))
    assert db.notices == [] and db.calls == []
    _run(svc.remember_block(db, user_id=USER_B, period="session", resets_at=NOW))
    assert [r["user_id"] for r in db.notices] == [USER_B]


def test_unknown_period_is_ignored(flags) -> None:
    db = FakeDB()
    _run(svc.remember_block(db, user_id=USER_A, period="ocr", resets_at=NOW))
    assert db.notices == []


def test_remember_block_never_raises(flags) -> None:
    db = FakeDB()
    db.broken = True
    _run(svc.remember_block(db, user_id=USER_A, period="session", resets_at=NOW))  # no exception


# ---------------------------------------------------------------------------
# run_due_notices
# ---------------------------------------------------------------------------


def test_points_back_sends_one_fixed_push_and_stamps_the_row(flags, expo, standing) -> None:
    db = FakeDB()
    db.notices.append(_notice())
    db.tables[app_push_service.TABLE].append(_token_row())

    stats = _run(svc.run_due_notices(db))

    assert stats == {"sent": 1}
    assert expo.requests == [[{
        "to": TOK_A, "title": "ريحان", "body": "تجدّد رصيدك — يمكنك متابعة العمل",
        "data": {"kind": "quota_reset"}, "channelId": "turn-ready",
        "priority": "high", "sound": "default", "ttl": 21600,
    }]]
    assert db.notice()["notified_at"] is not None
    # The next tick finds nothing due: one push per block.
    assert _run(svc.run_due_notices(db)) == {}
    assert len(expo.requests) == 1


def test_user_who_already_came_back_gets_no_push(flags, expo, standing) -> None:
    db = FakeDB()
    n = _notice()
    db.notices.append(n)
    db.tables[app_push_service.TABLE].append(_token_row())
    db.tables["messages"].append({"message_id": "m1", "owner": USER_A, "role": "user",
                                  "created_at": (_ts(n["blocked_at"]) + timedelta(minutes=10)).isoformat()})
    assert _run(svc.run_due_notices(db)) == {"came_back": 1}
    assert expo.requests == [] and db.notices == []
    assert standing.calls == []  # decided before the quota read
    # messages<->conversations has TWO FKs in prod (compacted_through_message_id):
    # a bare `conversations!inner` embed is refused (PGRST201) — name the FK.
    (msg_select,) = [c for t, c in db.selects if t == "messages"]
    assert "conversations!messages_conversation_id_fkey!inner(user_id)" in msg_select


def test_messages_before_the_block_or_by_others_do_not_count(flags, expo, standing) -> None:
    db = FakeDB()
    n = _notice()
    db.notices.append(n)
    db.tables[app_push_service.TABLE].append(_token_row())
    blocked = _ts(n["blocked_at"])
    db.tables["messages"].extend([
        {"message_id": "m0", "owner": USER_A, "role": "user", "created_at": (blocked - timedelta(minutes=1)).isoformat()},
        {"message_id": "m1", "owner": USER_A, "role": "assistant", "created_at": (blocked + timedelta(minutes=1)).isoformat()},
        {"message_id": "m2", "owner": USER_B, "role": "user", "created_at": (blocked + timedelta(minutes=1)).isoformat()},
    ])
    assert _run(svc.run_due_notices(db)) == {"sent": 1}


def test_still_out_of_points_waits_for_the_new_reset(flags, expo, standing) -> None:
    db = FakeDB()
    db.notices.append(_notice(period="weekly"))
    later = NOW + timedelta(hours=7)
    standing.value = quota.OrdStanding(locked=False, period="weekly", resets_at=later)

    assert _run(svc.run_due_notices(db)) == {"still_blocked": 1}
    row = db.notice()
    assert row["notified_at"] is None and _ts(row["next_check_at"]) == later
    assert expo.requests == []


def test_recheck_is_never_sooner_than_the_next_tick(flags, expo, standing) -> None:
    db = FakeDB()
    db.notices.append(_notice())
    standing.value = quota.OrdStanding(locked=False, period="session", resets_at=NOW - timedelta(seconds=5))
    _run(svc.run_due_notices(db))
    assert _ts(db.notice()["next_check_at"]) >= NOW + svc.RECHECK_FLOOR


def test_locked_plan_drops_the_row(flags, expo, standing) -> None:
    db = FakeDB()
    db.notices.append(_notice())
    standing.value = quota.OrdStanding(locked=True)
    assert _run(svc.run_due_notices(db)) == {"locked": 1}
    assert db.notices == [] and expo.requests == []


def test_no_app_install_stamps_the_row_without_a_request(flags, expo, standing) -> None:
    db = FakeDB()
    db.notices.append(_notice())
    assert _run(svc.run_due_notices(db)) == {"no_app": 1}
    assert expo.requests == [] and db.notice()["notified_at"] is not None


def test_rows_not_yet_due_are_left_alone(flags, expo, standing) -> None:
    db = FakeDB()
    db.notices.append(_notice(due_ago=-timedelta(hours=2)))
    assert _run(svc.run_due_notices(db)) == {}
    assert standing.calls == [] and db.notice()["notified_at"] is None


def test_a_newer_block_during_the_tick_wins_the_race(flags, expo, standing, monkeypatch) -> None:
    db = FakeDB()
    db.notices.append(_notice())
    db.tables[app_push_service.TABLE].append(_token_row())

    async def _reblocked(_supabase: Any, user_id: str) -> quota.OrdStanding:
        # Another send was refused between the scan and the claim.
        db.notice(user_id)["blocked_at"] = (NOW + timedelta(seconds=1)).isoformat()
        return quota.OrdStanding(locked=False)

    monkeypatch.setattr(svc.quota, "ord_standing", _reblocked)
    assert _run(svc.run_due_notices(db)) == {"raced": 1}
    assert expo.requests == [] and db.notice()["notified_at"] is None


def test_user_taken_off_the_allowlist_is_dropped(flags, expo, standing) -> None:
    db = FakeDB()
    db.notices.append(_notice())
    flags(enabled=True, users=USER_B)
    assert _run(svc.run_due_notices(db)) == {"off_for_user": 1}
    assert db.notices == [] and expo.requests == []


def test_stale_rows_are_pruned(flags, expo, standing) -> None:
    db = FakeDB()
    db.notices.append(_notice(blocked_ago=timedelta(days=50), due_ago=-timedelta(days=1)))
    db.notices.append(_notice(USER_B, blocked_ago=timedelta(days=2), due_ago=-timedelta(days=1)))
    _run(svc.run_due_notices(db))
    assert [r["user_id"] for r in db.notices] == [USER_B]


@pytest.mark.parametrize("kw", [{"enabled": False}, {"expo": False}])
def test_switched_off_job_reads_nothing(flags, expo, standing, kw) -> None:
    db = FakeDB()
    db.notices.append(_notice())
    flags(**kw)
    assert _run(svc.run_due_notices(db)) == {}
    assert db.calls == [] and expo.requests == []


def test_one_bad_row_never_stops_the_tick(flags, expo, standing, monkeypatch) -> None:
    db = FakeDB()
    db.notices.extend([_notice(USER_A, due_ago=timedelta(minutes=2)), _notice(USER_B)])
    db.tables[app_push_service.TABLE].append(_token_row(USER_B))

    async def _flaky(_supabase: Any, user_id: str) -> quota.OrdStanding:
        if user_id == USER_A:
            raise RuntimeError("rpc down")
        return quota.OrdStanding(locked=False)

    monkeypatch.setattr(svc.quota, "ord_standing", _flaky)
    assert _run(svc.run_due_notices(db)) == {"error": 1, "sent": 1}
    assert db.notice(USER_A)["notified_at"] is None  # tried again next tick


def test_tick_never_raises_when_the_db_is_down(flags, expo, standing) -> None:
    db = FakeDB()
    db.broken = True
    assert _run(svc.run_due_notices(db)) == {"error": 1}


# ---------------------------------------------------------------------------
# The message carries no content
# ---------------------------------------------------------------------------


def test_reset_message_is_fixed_and_content_free() -> None:
    msg = app_push_service.build_quota_reset_message(TOK_A)
    assert msg["data"] == {"kind": "quota_reset"}
    assert (msg["title"], msg["body"]) == ("ريحان", "تجدّد رصيدك — يمكنك متابعة العمل")
    assert set(inspect.signature(app_push_service.build_quota_reset_message).parameters) == {"token"}
    assert set(inspect.signature(app_push_service.notify_quota_reset_app).parameters) == {"user_id", "supabase"}
