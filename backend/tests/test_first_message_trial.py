"""Automatic first-message free trial (migration 253) — the backend around the SQL rule.

The rule itself (switch, web-trial eligibility, 3 / 7 days, one trial ever) is
the migration's self-test. These guard what the backend adds:

* **Never raises.** It runs after the send's in-flight slot is reserved: an RPC
  or Redis failure is "no trial", never a broken send.
* **Negative answers are cached** so they stop costing an RPC per message:
  ``claimed_before`` / ``claimed`` for 30 days, ``not_eligible`` for 10
  minutes, ``off`` for 1 minute; an unknown answer is not cached.
* **The send carries it:** claimed before the quota gate, announced with
  ``free_trial_started`` right after ``message_start``; nothing extra otherwise.
Offline; ``asyncio.run`` (CI has no pytest-asyncio).
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

import backend.app.services.message_service as ms
from backend.app.services import first_message_trial as trial
from shared import quota

USER = "aaaaaaaa-0000-0000-0000-000000000001"
CONV = "cccccccc-0000-0000-0000-000000000003"


class _Rpc:
    def __init__(self, fake: "FakeSupabase") -> None:
        self._fake = fake

    def execute(self) -> Any:
        if self._fake.fail:
            raise RuntimeError("db down")
        return SimpleNamespace(data=self._fake.rows)


class FakeSupabase:
    def __init__(self, action: str | None = "claimed", days: int = 3) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail = False
        claimed = action == "claimed"
        self.rows: list[dict] = [] if action is None else [{
            "trial_plan_id": f"marketing_lawyer_{days}" if claimed else None,
            "trial_name_ar": "ترويجي" if claimed else None,
            "trial_expires_at": "2026-12-19T10:00:00+00:00" if claimed else None,
            "trial_days": days if claimed else None,
            "action": action,
        }]

    def rpc(self, name: str, params: dict) -> _Rpc:
        self.calls.append((name, params))
        return _Rpc(self)


class FakeRedis:
    def __init__(self, fail: bool = False) -> None:
        self.store: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.fail = fail

    async def get(self, key: str):
        if self.fail:
            raise ConnectionError("redis down")
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int | None = None):
        if self.fail:
            raise ConnectionError("redis down")
        self.store[key] = value
        self.ttl[key] = ex or 0


def claim(redis: Any, fake: FakeSupabase) -> Any:
    return asyncio.run(trial.maybe_start_first_message_trial(redis, fake, USER))


# ── the service ─────────────────────────────────────────────────────────────

def test_claimed_returns_the_event_payload():
    fake = FakeSupabase("claimed")
    out = claim(FakeRedis(), fake)
    assert out == {
        "plan_id": "marketing_lawyer_3",
        "expires_at": "2026-12-19T10:00:00+00:00",
        "days": 3,
        "message_ar": "بدأت تجربتك المجانية — 3 أيام",
    }
    assert fake.calls == [("claim_first_message_trial", {"p_user_id": USER})]


def test_professions_week_reads_as_a_week():
    out = claim(FakeRedis(), FakeSupabase("claimed", days=7))
    assert out["days"] == 7
    assert out["plan_id"] == "marketing_lawyer_7"
    assert out["message_ar"] == "بدأت تجربتك المجانية — أسبوع"


@pytest.mark.parametrize("days", [3, 7, 14, 5])
def test_copy_is_arabic_with_latin_digits(days):
    text = trial.message_ar(days)
    assert text.startswith("بدأت تجربتك المجانية — ")
    assert not any("٠" <= ch <= "٩" for ch in text)


def test_missing_days_falls_back_to_three():
    fake = FakeSupabase("claimed")
    fake.rows[0]["trial_days"] = None
    assert claim(FakeRedis(), fake)["days"] == 3


@pytest.mark.parametrize("action,ttl", [
    ("claimed_before", 30 * 24 * 3600),
    ("not_eligible", 10 * 60),
    ("off", 60),
])
def test_negative_answers_are_cached_and_skip_the_rpc(action, ttl):
    redis, fake = FakeRedis(), FakeSupabase(action)
    assert claim(redis, fake) is None
    assert claim(redis, fake) is None
    assert len(fake.calls) == 1
    (key,) = redis.store
    assert USER in key and redis.ttl[key] == ttl


def test_a_claim_is_cached_so_the_next_message_skips_the_rpc():
    redis, fake = FakeRedis(), FakeSupabase("claimed")
    assert claim(redis, fake)["days"] == 3
    assert claim(redis, fake) is None
    assert len(fake.calls) == 1


@pytest.mark.parametrize("action", [None, "something_new"])
def test_unknown_answers_are_not_cached(action):
    redis, fake = FakeRedis(), FakeSupabase(action)
    if action is not None:
        fake.rows[0]["action"] = action
    assert claim(redis, fake) is None
    assert claim(redis, fake) is None
    assert len(fake.calls) == 2
    assert redis.store == {}


def test_rpc_error_fails_open():
    fake = FakeSupabase("claimed")
    fake.fail = True
    assert claim(FakeRedis(), fake) is None


def test_redis_error_is_ignored_and_the_claim_still_runs():
    fake = FakeSupabase("claimed")
    assert claim(FakeRedis(fail=True), fake)["days"] == 3
    fake2 = FakeSupabase("claimed_before")
    assert claim(FakeRedis(fail=True), fake2) is None


def test_no_redis_still_works():
    assert claim(None, FakeSupabase("claimed"))["plan_id"] == "marketing_lawyer_3"


def test_a_client_without_rpc_fails_open():
    assert claim(FakeRedis(), object()) is None  # type: ignore[arg-type]


# ── the send ────────────────────────────────────────────────────────────────

class _Chain:
    def __getattr__(self, _name: str):
        return lambda *a, **k: self

    def execute(self) -> Any:
        return SimpleNamespace(data=[])


class _Supabase:
    def table(self, _name: str) -> _Chain:
        return _Chain()


def _stream(monkeypatch, started: dict | None) -> tuple[list[tuple[str, dict]], list[str]]:
    order: list[str] = []

    async def _trial(_redis, _supabase, user_id):
        assert user_id == USER
        order.append("trial")
        return started

    async def _check(*_a, **_k):
        order.append("quota")
        return None

    async def _handle(**_kw):
        yield {"type": "token", "text": "الجواب."}
        yield {"type": "done", "usage": {}}

    from shared.privacy import PrivacyCodec

    monkeypatch.setattr(ms, "maybe_start_first_message_trial", _trial)
    monkeypatch.setattr(quota, "check", _check)
    monkeypatch.setattr(ms, "handle_message", _handle)
    monkeypatch.setattr(ms, "_insert_turn_rows", lambda *a, **k: None)
    monkeypatch.setattr(ms, "write_audit_log", lambda *a, **k: None)
    monkeypatch.setattr(ms, "build_turn_codec",
                        lambda *a, **k: PrivacyCodec(real_to_fake={}, fake_to_real={}, enabled=False))
    ms._active_runs.pop(CONV, None)

    async def _connected() -> bool:
        return False

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None)),
                              is_disconnected=_connected)

    async def _drain() -> list[str]:
        return [chunk async for chunk in ms.send_message_stream(
            _Supabase(), user_id=USER, conversation_id=CONV,
            conv={"conversation_id": CONV, "case_id": None, "message_count": 0},
            content="سؤال أول", request=request, attachment_ids=None,
        )]

    events: list[tuple[str, dict]] = []
    for chunk in asyncio.run(_drain()):
        lines = dict(ln.split(": ", 1) for ln in chunk.strip().splitlines() if ": " in ln)
        events.append((lines.get("event", ""), json.loads(lines.get("data", "{}"))))
    ms._active_runs.pop(CONV, None)
    return events, order


def test_a_started_trial_is_announced_right_after_message_start(monkeypatch):
    payload = {"plan_id": "marketing_lawyer_3", "expires_at": "2026-12-19T10:00:00+00:00",
               "days": 3, "message_ar": trial.message_ar(3)}
    events, order = _stream(monkeypatch, payload)
    names = [n for n, _ in events]
    i = names.index("message_start")
    assert names[i + 1] == "free_trial_started"
    assert dict(events)["free_trial_started"] == payload
    assert names.count("free_trial_started") == 1
    # Claimed BEFORE the quota gate, so the trial's limits apply to this message.
    assert order[:2] == ["trial", "quota"]


def test_no_trial_no_event(monkeypatch):
    events, order = _stream(monkeypatch, None)
    assert "free_trial_started" not in [n for n, _ in events]
    assert "message_start" in [n for n, _ in events]
    assert order[:2] == ["trial", "quota"]
