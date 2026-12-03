"""Automatic free trial at the first message, for every account (migration 253,
owner 2026-12-16).

The app has no way to claim the free trial, so it is no longer something a user
claims: any account that may take the web trial gets it the moment it sends a
message, on the web or in the app. No dialog, no button.
``message_service.send_message_stream`` calls
:func:`maybe_start_first_message_trial` just before its quota gate, so the
trial's limits already apply to that message.

The rule lives in SQL (``claim_first_message_trial``) and is the web trial's
own: ``free_trial_eligible`` (campaign on, effective plan free, no code
redeemed, outside a paid term's renewal window, never claimed a trial) and
``free_trial_plan`` (7 days for legal / specialist / entrepreneur, 3 days for
everyone else). ``free_trial_claims`` is one row per user, shared with the web
limit-dialog trial, so there is one trial per account, ever.

This module only adds two things around the RPC:

* **It never raises.** It runs after the send's in-flight slot is reserved; an
  exception there would leak the slot. Any failure means "no trial this time".
* **A Redis negative cache**, so accounts that will not get a trial stop costing
  an RPC on every message: ``claimed_before`` (and a fresh claim) for 30 days,
  because one trial is final; ``not_eligible`` (e.g. a paid plan, which may
  lapse) for 10 minutes; ``off`` for 1 minute, so flipping the switch takes
  effect quickly.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from supabase import Client as SupabaseClient

from shared.db.run import run_db

logger = logging.getLogger(__name__)

_SKIP_KEY = "first_message_trial:skip:{user_id}"
_SKIP_TTL_S: dict[str, int] = {
    "claimed_before": 30 * 24 * 3600,
    "claimed": 30 * 24 * 3600,
    "not_eligible": 10 * 60,
    "off": 60,
}


def trial_length_ar(days: int) -> str:
    """Same wording as the web trial card (``free-trial-content.ts``)."""
    if days == 7:
        return "أسبوع"
    if days == 14:
        return "أسبوعين"
    return f"{days} أيام"


def message_ar(days: int) -> str:
    return f"بدأت تجربتك المجانية — {trial_length_ar(days)}"


def _claim_rpc(supabase: SupabaseClient, user_id: str) -> dict:
    result = supabase.rpc("claim_first_message_trial", {"p_user_id": user_id}).execute()
    rows = getattr(result, "data", None) or []
    return rows[0] if rows and isinstance(rows[0], dict) else {}


async def _cached_skip(redis: Any, user_id: str) -> bool:
    if redis is None:
        return False
    try:
        return (await redis.get(_SKIP_KEY.format(user_id=user_id))) is not None
    except Exception as exc:  # noqa: BLE001 — a cache miss, never a failure
        logger.debug("first_message_trial: redis get failed: %s", exc)
        return False


async def _remember_skip(redis: Any, user_id: str, action: str) -> None:
    ttl = _SKIP_TTL_S.get(action)
    if redis is None or ttl is None:
        return
    try:
        await redis.set(_SKIP_KEY.format(user_id=user_id), action, ex=ttl)
    except Exception as exc:  # noqa: BLE001
        logger.debug("first_message_trial: redis set failed: %s", exc)


async def maybe_start_first_message_trial(
    redis: Any, supabase: SupabaseClient, user_id: str,
) -> Optional[dict]:
    """Start the free trial for ``user_id`` if it may take one.

    Returns the SSE payload for ``free_trial_started`` when THIS call started
    the trial, else ``None``. Never raises.
    """
    try:
        if await _cached_skip(redis, user_id):
            return None
        row = await run_db(_claim_rpc, supabase, user_id)
        action = row.get("action")
        await _remember_skip(redis, user_id, action or "")
        if action != "claimed":
            return None
        days = row.get("trial_days")
        days = days if isinstance(days, int) and days > 0 else 3
        expires = row.get("trial_expires_at")
        logger.info(
            "first-message trial started: user=%s plan=%s days=%s",
            user_id, row.get("trial_plan_id"), days,
        )
        return {
            "plan_id": row.get("trial_plan_id"),
            "expires_at": expires if isinstance(expires, str) or expires is None else str(expires),
            "days": days,
            "message_ar": message_ar(days),
        }
    except Exception as exc:  # noqa: BLE001 — a promotion must never block a send
        logger.warning("first_message_trial: claim failed for user=%s: %s", user_id, exc)
        return None
