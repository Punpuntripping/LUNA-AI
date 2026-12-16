"""«رسائل ريحان» — product announcements (.claude/plans/announcements.md).

Sync functions, run through ``run_db`` from ``api/announcements.py``.

Visibility has ONE definition: the ``get_user_announcements_v2(p_user_id,
p_surface)`` RPC (migrations 189 → 237 → 245 → 251) — published, for this
user's audience (everyone / paying subscribers / used the app / an offer
campaign), AND shown on the caller's surface (``announcements.surfaces``).
``mark_read`` re-reads that same list before it writes, so a receipt can only
ever be stored for a message the caller can see on that surface.

Surface (251): a request carrying ``X-App-Platform: ios|android`` — every
native app build sends it — is ``"app"``; anything else (the website never sends
it) is ``"web"``. A ``surfaces = '{web}'`` message (e.g. "download the app")
therefore never reaches the app.

Deploy order: if v2 is not in the database yet (PGRST202 — 251 not applied),
the single-argument ``get_user_announcements`` is used instead. That is safe
for either surface: before 251 no message can be web- or app-only, and from 251
on that function returns only messages shown on every surface.

The service-role client bypasses RLS (both tables have no client policies), so
every read and write here is scoped to the caller's ``user_id``.
"""
from __future__ import annotations

import logging
from typing import Any, Literal, Optional

from supabase import Client as SupabaseClient

from backend.app.middleware.app_version import NATIVE_PLATFORMS

logger = logging.getLogger(__name__)

Surface = Literal["web", "app"]

#: PostgREST: the function is not in its schema cache (251 not applied yet).
_PGRST_NO_FUNCTION = "PGRST202"


def surface_for(platform_header: Optional[str]) -> Surface:
    """``"app"`` for ``X-App-Platform`` ios/android (case-insensitive,
    trimmed), ``"web"`` for anything else — including no header."""
    if platform_header and platform_header.strip().lower() in NATIVE_PLATFORMS:
        return "app"
    return "web"


def _is_missing_function(exc: Exception) -> bool:
    code = str(getattr(exc, "code", "") or "")
    return code == _PGRST_NO_FUNCTION or _PGRST_NO_FUNCTION in str(exc)


def _visible_rows(
    supabase: SupabaseClient, user_id: str, surface: Surface
) -> list[dict[str, Any]]:
    try:
        result = supabase.rpc(
            "get_user_announcements_v2", {"p_user_id": user_id, "p_surface": surface}
        ).execute()
    except Exception as exc:  # noqa: BLE001
        if not _is_missing_function(exc):
            raise
        logger.warning(
            "announcements: get_user_announcements_v2 missing (migration 251 not "
            "applied) — falling back to get_user_announcements (everywhere-messages only)"
        )
        result = supabase.rpc("get_user_announcements", {"p_user_id": user_id}).execute()
    return list(result.data or [])


def list_for_user(
    supabase: SupabaseClient, user_id: str, surface: Surface
) -> dict[str, Any]:
    """Newest first (the RPC orders and caps at 50), in the contract shape of
    ``frontend/lib/contracts/announcements.ts``. ``unread_count`` is counted
    from the same surface-filtered list, so the bell matches what is listed."""
    items = [
        {
            "announcement_id": row["announcement_id"],
            "title": row["title"],
            "body_md": row["body_md"],
            "link_label": row.get("link_label"),
            "link_url": row.get("link_url"),
            "published_at": row["published_at"],
            "read": bool(row.get("is_read")),
        }
        for row in _visible_rows(supabase, user_id, surface)
    ]
    return {
        "items": items,
        "unread_count": sum(1 for item in items if not item["read"]),
    }


def mark_read(
    supabase: SupabaseClient, user_id: str, ids: list[str], surface: Surface
) -> int:
    """Store a read receipt for each of ``ids`` the caller can see on
    ``surface`` and has not read yet. Ids outside the caller's list are dropped
    silently (no oracle for which messages exist). Returns how many receipts
    were written."""
    wanted = {i.lower() for i in ids}
    fresh = [
        row["announcement_id"]
        for row in _visible_rows(supabase, user_id, surface)
        if str(row["announcement_id"]).lower() in wanted and not row.get("is_read")
    ]
    if not fresh:
        return 0
    supabase.table("announcement_reads").upsert(
        [{"user_id": user_id, "announcement_id": a_id} for a_id in fresh],
        on_conflict="user_id,announcement_id",
        ignore_duplicates=True,
    ).execute()
    return len(fresh)
