"""On/off check for the search assessor (``SEARCH_ASSESSOR_ENABLED`` +
``SEARCH_ASSESSOR_USERS``).

Plan: ``.claude/plans/search_assessor_threads.md`` §11. A leaf module, like
``angle_map_flags.py``: the flag is on, and either no allowlist is set or this user
is on it. Every plan, free included (Q4, owner 2026-12-01).
"""
from __future__ import annotations

from typing import Any

from shared.config import get_settings

from .segmenter_flags import _on_for


def search_assessor_enabled(user_id: Any) -> bool:
    """``SEARCH_ASSESSOR_ENABLED`` and (no ``SEARCH_ASSESSOR_USERS`` allowlist, or
    ``user_id`` — a ``users.user_id`` — is on it). Never raises; off on error (off is
    today's behaviour)."""
    try:
        settings = get_settings()
        return _on_for(
            getattr(settings, "SEARCH_ASSESSOR_ENABLED", False),
            getattr(settings, "SEARCH_ASSESSOR_USERS", None),
            user_id,
        )
    except Exception:  # noqa: BLE001
        return False


__all__ = ["search_assessor_enabled"]
