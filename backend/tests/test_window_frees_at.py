"""A spent rolling window counts down to when it is back UNDER its limit
(migration 252, shared/quota ``_attach_frees_at`` / ``_window_reset``).

Owner report 2026-12-16: blocked weekly, told "29 minutes", then "one day".
The countdown had been the oldest call + 7 days, which is only when the used
figure first DROPS. A tiny oldest call aged out and the user was still over.

Pinned here:
  * the gate's block, the usage dialog and ord_standing (the «تجدّد رصيدك»
    job) all report ``get_user_window_frees_at``'s time for a spent window;
  * the binding-window choice uses that true time (a week that will not free
    for a day outranks a session that frees in 2 h);
  * the free plan's 30-day window gets the same treatment;
  * a window under its limit never triggers the second read;
  * a failed, missing or already-past value falls back to oldest + window, and
    the send is still refused: enforcement is untouched.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest

from shared import quota


USER = "aaaaaaaa-0000-0000-0000-0000000000f1"

PLANS = [
    {"plan_id": "free", "price_sar": None, "points_session": None,
     "points_weekly": None, "points_monthly": 5, "max_parallel_runs": 1},
    {"plan_id": "pro", "price_sar": 94.90, "points_session": 20,
     "points_weekly": 100, "points_monthly": None, "max_parallel_runs": 1},
    {"plan_id": "max", "price_sar": 219.90, "points_session": 100,
     "points_weekly": 500, "points_monthly": None, "max_parallel_runs": 5},
]

NO_EXTRA = {"granted_points": 0, "remaining_points": 0, "spent_points": 0,
            "next_expires_at": None, "active_grants": 0}

FREES_RPC = "get_user_window_frees_at"


# ── fakes ───────────────────────────────────────────────────────────────────

class _Res:
    def __init__(self, data: Any) -> None:
        self.data = data


class _Chain:
    def __init__(self, fake: "FakeSupabase", table: str) -> None:
        self._fake = fake
        self._table = table

    def __getattr__(self, _name: str):          # select / eq / in_ / order …
        return lambda *_a, **_kw: self

    def execute(self) -> _Res:
        if self._table == "plans":
            return _Res([dict(r) for r in PLANS])
        return _Res([])


class _Rpc:
    def __init__(self, fake: "FakeSupabase", name: str, params: dict) -> None:
        self._fake, self._name, self._params = fake, name, params

    def execute(self) -> _Res:
        self._fake.rpc_calls.append((self._name, dict(self._params)))
        if self._name == "get_user_quota_state":
            return _Res([dict(self._fake.quota_row)])
        if self._name == FREES_RPC:
            if self._fake.frees_fail:
                raise RuntimeError("simulated get_user_window_frees_at failure")
            return _Res([dict(self._fake.frees_row)])
        if self._name == "extra_usage_state":
            return _Res([dict(NO_EXTRA)])
        return _Res([])


class FakeSupabase:
    def __init__(self, quota_row: dict, frees_row: Optional[dict] = None) -> None:
        self.quota_row = quota_row
        self.frees_row = frees_row or {"weekly_frees_at": None, "monthly_frees_at": None}
        self.frees_fail = False
        self.rpc_calls: list[tuple[str, dict]] = []

    def table(self, name: str) -> _Chain:
        return _Chain(self, name)

    def rpc(self, name: str, params: dict) -> _Rpc:
        return _Rpc(self, name, params)

    def frees_calls(self) -> list[dict]:
        return [p for n, p in self.rpc_calls if n == FREES_RPC]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def qrow(
    plan: str = "pro",
    *,
    session: tuple[Optional[float], float] = (None, 0.0),
    weekly: tuple[Optional[float], float] = (None, 0.0),
    monthly: tuple[Optional[float], float] = (None, 0.0),
    session_oldest: Optional[datetime] = None,
    weekly_oldest: Optional[datetime] = None,
    monthly_oldest: Optional[datetime] = None,
) -> dict:
    """A get_user_quota_state row; each window is (limit, used points)."""
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    return {
        "locked": False,
        "plan_id": plan,
        "plan_name_ar": plan,
        "effective_plan_id": plan,
        "effective_name_ar": plan,
        "expires_at": None,
        "is_expired": False,
        "points_session": session[0],
        "session_cost": session[1] / quota.POINTS_PER_USD,
        "session_oldest": iso(session_oldest),
        "points_weekly": weekly[0],
        "weekly_cost": weekly[1] / quota.POINTS_PER_USD,
        "weekly_oldest": iso(weekly_oldest),
        "points_monthly": monthly[0],
        "monthly_cost": monthly[1] / quota.POINTS_PER_USD,
        "monthly_oldest": iso(monthly_oldest),
        "ocr_pages_monthly": None,
        "ocr_pages": 0,
        "ocr_oldest": None,
        "library_unlocks_limit": 200,
        "library_unlocks_used": 0,
        "library_period_key": f"{plan}:20261201:0",
        "library_period_resets_at": None,
    }


def run(coro):
    return asyncio.run(coro)


def _close(a: datetime, b: datetime, s: float = 2.0) -> bool:
    return abs((a - b).total_seconds()) <= s


def _blocked(fake: FakeSupabase) -> quota.QuotaExceeded:
    with pytest.raises(quota.QuotaExceeded) as ei:
        run(quota.check(None, fake, USER))
    return ei.value


# The xl0rch shape: 102.5 / 100 weekly. The oldest call ages out in 30 min but
# frees ~1 point, so the window is really back under 100 in ~25 h.
def _xl0rch(frees_in: Optional[timedelta] = timedelta(hours=25)) -> FakeSupabase:
    now = _now()
    row = qrow("pro", session=(20, 0.0), weekly=(100, 102.5),
               weekly_oldest=now - timedelta(days=7) + timedelta(minutes=30))
    frees = {"weekly_frees_at": (now + frees_in).isoformat() if frees_in else None,
             "monthly_frees_at": None}
    return FakeSupabase(row, frees)


# ── the gate's block ────────────────────────────────────────────────────────

def test_spent_weekly_block_counts_down_to_back_under_the_limit():
    fake = _xl0rch()
    qe = _blocked(fake)
    assert qe.period == "weekly" and qe.reason == "limit"
    assert _close(qe.resets_at, _now() + timedelta(hours=25))
    assert qe.to_event_payload()["resets_at"] == qe.resets_at.isoformat()
    # Asked with the EFFECTIVE weekly limit in USD; the free window not asked.
    (args,) = fake.frees_calls()
    assert args == {"p_user_id": USER, "p_weekly_limit_usd": 1.0, "p_monthly_limit_usd": None}


def test_failed_frees_read_keeps_the_old_countdown_and_still_blocks():
    fake = _xl0rch()
    fake.frees_fail = True
    qe = _blocked(fake)
    assert qe.reason == "limit"
    assert _close(qe.resets_at, _now() + timedelta(minutes=30))


def test_no_frees_value_keeps_the_old_countdown():
    qe = _blocked(_xl0rch(frees_in=None))
    assert _close(qe.resets_at, _now() + timedelta(minutes=30))


def test_a_frees_value_already_past_is_ignored():
    qe = _blocked(_xl0rch(frees_in=-timedelta(minutes=5)))
    assert _close(qe.resets_at, _now() + timedelta(minutes=30))


def test_under_the_limit_never_asks_and_passes():
    now = _now()
    fake = FakeSupabase(qrow("pro", session=(20, 3.0), weekly=(100, 60.0),
                             session_oldest=now - timedelta(hours=1),
                             weekly_oldest=now - timedelta(days=3)))
    run(quota.check(None, fake, USER))
    assert fake.frees_calls() == []


def test_binding_window_uses_the_true_weekly_time():
    # Session spent, frees in 2 h. Weekly spent, oldest call ages out in 30 min
    # but the week is really back only in a day. The user is stuck a DAY:
    # report the week (before 252 this said "session, 2 h").
    now = _now()
    row = qrow("pro", session=(20, 21.0), weekly=(100, 104.0),
               session_oldest=now - timedelta(hours=3),
               weekly_oldest=now - timedelta(days=7) + timedelta(minutes=30))
    fake = FakeSupabase(row, {"weekly_frees_at": (now + timedelta(days=1)).isoformat(),
                              "monthly_frees_at": None})
    qe = _blocked(fake)
    assert qe.period == "weekly"
    assert _close(qe.resets_at, now + timedelta(days=1))


def test_session_still_binds_when_the_week_frees_first():
    now = _now()
    row = qrow("pro", session=(20, 21.0), weekly=(100, 104.0),
               session_oldest=now - timedelta(hours=1),            # frees in 4 h
               weekly_oldest=now - timedelta(days=7) + timedelta(minutes=30))
    fake = FakeSupabase(row, {"weekly_frees_at": (now + timedelta(hours=2)).isoformat(),
                              "monthly_frees_at": None})
    qe = _blocked(fake)
    assert qe.period == "session"
    assert _close(qe.resets_at, now + timedelta(hours=4))


def test_free_plan_30_day_window_counts_down_to_back_under_the_limit():
    # 5.2 / 5 over 30 days. A tiny call from 29 days ago ages out tomorrow;
    # the window is really usable again in 20 days.
    now = _now()
    row = qrow("free", monthly=(5, 5.2),
               monthly_oldest=now - timedelta(days=30) + timedelta(days=1))
    fake = FakeSupabase(row, {"weekly_frees_at": None,
                              "monthly_frees_at": (now + timedelta(days=20)).isoformat()})
    qe = _blocked(fake)
    assert qe.period == "monthly"
    assert _close(qe.resets_at, now + timedelta(days=20))
    (args,) = fake.frees_calls()
    assert args == {"p_user_id": USER, "p_weekly_limit_usd": None, "p_monthly_limit_usd": 0.05}


# ── the usage dialog + the «تجدّد رصيدك» job read the same time ─────────────

def test_usage_report_weekly_bar_shows_the_true_time():
    fake = _xl0rch()
    report = run(quota.current_usage_report(None, fake, USER))
    weekly = report["points"]["weekly"]
    assert weekly["used"] == 102.5
    assert _close(datetime.fromisoformat(weekly["resets_at"]), _now() + timedelta(hours=25))
    # The session bar is untouched: nothing spent → no countdown.
    assert report["points"]["session"]["resets_at"] is None


def test_usage_report_unspent_weekly_bar_keeps_oldest_plus_seven_days():
    now = _now()
    oldest = now - timedelta(days=3)
    fake = FakeSupabase(qrow("pro", session=(20, 0.0), weekly=(100, 40.0), weekly_oldest=oldest))
    report = run(quota.current_usage_report(None, fake, USER))
    assert _close(datetime.fromisoformat(report["points"]["weekly"]["resets_at"]),
                  oldest + timedelta(days=7))
    assert fake.frees_calls() == []


def test_ord_standing_reports_the_true_time():
    standing = run(quota.ord_standing(_xl0rch(), USER))
    assert standing.locked is False
    assert standing.period == "weekly"
    assert _close(standing.resets_at, _now() + timedelta(hours=25))
