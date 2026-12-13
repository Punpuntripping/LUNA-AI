"""«تجدّد رصيدك» — app push once a blocked user's points are back.

Owner request 2026-12-13: tell the user their usage has reset, so they know
they can use Rayhan again. Covers the 5-hour session block, the weekly window
and the free plan's 30-day window; only users who actually hit the limit; app
push only. Table: migration 249 (quota_reset_notices, one row per user).

Two halves:

* ``remember_block`` — message_service calls it when a send is refused with
  ``quota_exceeded`` (meter ord, reason limit). Upserts the user's row: the
  window that blocked, when, and when to look again (the block's
  ``resets_at``). Best-effort, never raises: the refusal must stay a refusal.

* ``run_due_notices`` — the 5-minute scheduler job (backend/app/main.py). For
  every due row not yet answered:
    1. the user already came back (a user message after the block) → drop the
       row, no push: they know;
    2. no plan / locked → drop the row;
    3. still out of points (a rolling weekly window can stay spent after its
       oldest call ages out) → look again at the new reset, never sooner than
       the next tick;
    4. points in every window → claim the row (notified_at), then push to the
       user's app installs (``app_push_service.notify_quota_reset_app``).
  Claim-then-send: two overlapping ticks can never both push.

Gates: QUOTA_RESET_PUSH_ENABLED (+ QUOTA_RESET_PUSH_USERS allowlist) for
recording and sending, and EXPO_PUSH_ENABLED for sending. Off = nothing
recorded, nothing sent.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from supabase import Client as SupabaseClient

from backend.app.services import app_push_service
from shared import quota
from shared.config import get_settings
from shared.db.run import run_db
from shared.observability import get_logfire

logger = logging.getLogger(__name__)
_logfire = get_logfire()

TABLE = "quota_reset_notices"
PERIODS = frozenset({"session", "weekly", "monthly"})

SCAN_LIMIT = 200                       # rows per tick (≈ 400 blocks a month today)
RECHECK_FLOOR = timedelta(minutes=5)   # = the job's period: never look again sooner
KEEP = timedelta(days=45)              # a block older than this is stale either way


# ============================================
# Gates
# ============================================

def quota_reset_push_enabled(user_id: Any) -> bool:
    """QUOTA_RESET_PUSH_ENABLED and (no QUOTA_RESET_PUSH_USERS allowlist, or
    ``user_id`` — a users.user_id — is on it). Never raises; off on error."""
    try:
        settings = get_settings()
        if not getattr(settings, "QUOTA_RESET_PUSH_ENABLED", False):
            return False
        raw = getattr(settings, "QUOTA_RESET_PUSH_USERS", None)
        allowed = {u.strip() for u in str(raw or "").split(",") if u.strip()}
        return not allowed or str(user_id or "") in allowed
    except Exception:  # noqa: BLE001
        return False


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).isoformat()


def _parse(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


# ============================================
# Recording a block (message_service)
# ============================================

def _upsert_block(
    supabase: SupabaseClient, user_id: str, period: str, resets_at: datetime, now: datetime,
) -> None:
    supabase.table(TABLE).upsert(
        {
            "user_id": user_id,
            "period": period,
            "blocked_at": _iso(now),
            "next_check_at": _iso(max(resets_at, now)),
            "notified_at": None,
        },
        on_conflict="user_id",
    ).execute()


async def remember_block(
    supabase: SupabaseClient, *, user_id: str, period: str, resets_at: datetime,
) -> None:
    """Remember that ``user_id`` ran out of points in ``period``. Never raises."""
    try:
        if period not in PERIODS or not quota_reset_push_enabled(user_id):
            return
        await run_db(
            _upsert_block, supabase, str(user_id), period, resets_at,
            datetime.now(timezone.utc),
        )
    except Exception:  # noqa: BLE001
        logger.warning("quota_reset: remember_block failed", exc_info=True)


# ============================================
# The job
# ============================================

def _due_rows(supabase: SupabaseClient, now: datetime) -> list[dict]:
    res = (
        supabase.table(TABLE)
        .select("user_id, period, blocked_at, next_check_at")
        .is_("notified_at", "null")
        .lte("next_check_at", _iso(now))
        .order("next_check_at")
        .limit(SCAN_LIMIT)
        .execute()
    )
    return list(res.data or [])


def _came_back(supabase: SupabaseClient, user_id: str, blocked_at: datetime) -> bool:
    """A user message saved after the block = a send that went through (the
    refused one is never saved). A run already in flight at the block saved
    its message before it, so it does not count.

    The embed names its FK: conversations.compacted_through_message_id is a
    second messages<->conversations link, and a bare `conversations!inner`
    is refused by PostgREST as ambiguous (PGRST201, prod 2026-12-13)."""
    res = (
        supabase.table("messages")
        .select("message_id, conversations!messages_conversation_id_fkey!inner(user_id)")
        .eq("conversations.user_id", user_id)
        .eq("role", "user")
        .gt("created_at", _iso(blocked_at))
        .limit(1)
        .execute()
    )
    return bool(res.data)


def _delete_row(supabase: SupabaseClient, user_id: str) -> None:
    supabase.table(TABLE).delete().eq("user_id", user_id).is_("notified_at", "null").execute()


def _push_back(supabase: SupabaseClient, user_id: str, next_check_at: datetime) -> None:
    (
        supabase.table(TABLE)
        .update({"next_check_at": _iso(next_check_at)})
        .eq("user_id", user_id)
        .is_("notified_at", "null")
        .execute()
    )


def _claim(supabase: SupabaseClient, user_id: str, blocked_at_raw: Any, now: datetime) -> bool:
    """Stamp notified_at iff the row is still the block we read (a newer block
    in between re-upserted it) and nobody stamped it first."""
    res = (
        supabase.table(TABLE)
        .update({"notified_at": _iso(now)})
        .eq("user_id", user_id)
        .eq("blocked_at", blocked_at_raw)
        .is_("notified_at", "null")
        .execute()
    )
    return bool(res.data)


def _prune(supabase: SupabaseClient, now: datetime) -> None:
    supabase.table(TABLE).delete().lt("blocked_at", _iso(now - KEEP)).execute()


async def _handle(supabase: SupabaseClient, row: dict, now: datetime) -> str:
    user_id = str(row["user_id"])
    if not quota_reset_push_enabled(user_id):
        await run_db(_delete_row, supabase, user_id)
        return "off_for_user"

    blocked_at = _parse(row.get("blocked_at")) or now
    if await run_db(_came_back, supabase, user_id, blocked_at):
        await run_db(_delete_row, supabase, user_id)
        return "came_back"

    standing = await quota.ord_standing(supabase, user_id)
    if standing.locked:
        await run_db(_delete_row, supabase, user_id)
        return "locked"
    if standing.period is not None:
        nxt = max(standing.resets_at or now, now + RECHECK_FLOOR)
        await run_db(_push_back, supabase, user_id, nxt)
        return "still_blocked"

    if not await run_db(_claim, supabase, user_id, row.get("blocked_at"), now):
        return "raced"
    sent = await app_push_service.notify_quota_reset_app(user_id, supabase=supabase)
    _logfire.info(
        "quota_reset.notified", period=row.get("period"), devices=sent,
        waited_s=int((now - blocked_at).total_seconds()),
    )
    return "sent" if sent else "no_app"


async def run_due_notices(supabase: Optional[SupabaseClient] = None) -> dict[str, int]:
    """One tick. Returns outcome counts. Never raises (the scheduler logs)."""
    stats: Counter[str] = Counter()
    try:
        if not getattr(get_settings(), "QUOTA_RESET_PUSH_ENABLED", False):
            return {}
        if not app_push_service.expo_push_enabled():
            return {}
        if supabase is None:
            from shared.db.client import get_supabase_client
            supabase = get_supabase_client()

        now = datetime.now(timezone.utc)
        rows = await run_db(_due_rows, supabase, now)
        for row in rows:
            try:
                stats[await _handle(supabase, row, now)] += 1
            except Exception:  # noqa: BLE001 — one bad row never stops the tick
                stats["error"] += 1
                logger.warning("quota_reset: row failed", exc_info=True)
        await run_db(_prune, supabase, now)
    except Exception:  # noqa: BLE001
        stats["error"] += 1
        logger.warning("quota_reset: tick failed", exc_info=True)
    if stats:
        _logfire.info("quota_reset.tick", **dict(stats))
    return dict(stats)
