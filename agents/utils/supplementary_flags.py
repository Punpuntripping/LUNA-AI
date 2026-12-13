"""On/off check for «البحث التكميلي» (``SUPPLEMENTARY_SEARCH_ENABLED`` +
``SUPPLEMENTARY_SEARCH_USERS``).

Plan: ``.claude/plans/supplementary_search.md`` §10. A leaf module, like
``search_assessor_flags.py``: the flag is on, and either no allowlist is set or
this user is on it. Off is today's deep search, byte-identical.
"""
from __future__ import annotations

from typing import Any

from shared.config import get_settings

from .segmenter_flags import _on_for


def supplementary_enabled(user_id: Any) -> bool:
    """``SUPPLEMENTARY_SEARCH_ENABLED`` and (no ``SUPPLEMENTARY_SEARCH_USERS``
    allowlist, or ``user_id`` — a ``users.user_id`` — is on it). Never raises; off
    on error (off is today's behaviour)."""
    try:
        settings = get_settings()
        return _on_for(
            getattr(settings, "SUPPLEMENTARY_SEARCH_ENABLED", False),
            getattr(settings, "SUPPLEMENTARY_SEARCH_USERS", None),
            user_id,
        )
    except Exception:  # noqa: BLE001
        return False


__all__ = ["supplementary_enabled"]
