"""What deep search receives from the artifact_analyzer, and the on/off check.

A leaf module: the router, the orchestrator and the planner all use it, and the
analyzer package imports too much to sit under any of them.

The block carries its own instruction, so the expander and aggregator prompts
need no change: every forwarded block already reaches them as
``<block label="...">``. It is not ``planner_brief``, whose contract is that it
supplements and never steers. This one steers, on purpose.
"""
from __future__ import annotations

from typing import Any, Mapping

from shared.config import get_settings

PRIOR_COVERAGE_LABEL = "prior_coverage"

_HEADER = (
    "This turn continues an earlier search in this conversation. What follows is "
    "already established: take it as given, do not search for it again and do not "
    "repeat it. Work only on what is still needed, and keep every fact stated here."
)

# A «البحث التكميلي» turn (supplementary_search.md §9, D4): the earlier report
# reaches the aggregator in full, so "do not repeat it" gives way to the
# reminder rule. "Do not search for it again" stays: the expanders read it.
_COMPLETION_HEADER = (
    "This turn continues an earlier search in this conversation. What follows is "
    "already established: take it as given and do not search for it again. Do not "
    "answer it again either: where a settled point matters to the new answer, "
    "recall it in one sentence that names the earlier report's card (WI-<n>). "
    "Work only on what is still needed, and keep every fact stated here."
)


def _on_for(enabled: Any, users: Any, user_id: str) -> bool:
    if not enabled:
        return False
    allowed = {u.strip() for u in (users or "").split(",") if u.strip()}
    return not allowed or str(user_id) in allowed


def analyzer_enabled(user_id: str) -> bool:
    """Flag on, and either no allowlist or this user is on it. Never raises."""
    try:
        settings = get_settings()
        return _on_for(settings.ARTIFACT_ANALYZER_ENABLED, settings.ARTIFACT_ANALYZER_USERS, user_id)
    except Exception:  # noqa: BLE001 — off is today's behaviour
        return False


def full_text_enabled(user_id: str) -> bool:
    """The analyzer's read_full_text, same rule as above. Never raises."""
    try:
        settings = get_settings()
        return _on_for(
            getattr(settings, "ARTIFACT_ANALYZER_FULL_TEXT_ENABLED", False),
            getattr(settings, "ARTIFACT_ANALYZER_FULL_TEXT_USERS", None),
            user_id,
        )
    except Exception:  # noqa: BLE001
        return False


#: A file attached to this message with more text than this (all of the
#: message's files together, ``content_md`` characters) sends a ``CheckPriorReports``
#: turn to a new deep search instead of the analyzer (plan analyzer_attachments.md D1).
NEW_FILE_MAX_CHARS = 1_000


def files_enabled(user_id: str) -> bool:
    """The analyzer's file rules (plan analyzer_attachments.md), same rule as above.
    Never raises."""
    try:
        settings = get_settings()
        return _on_for(
            getattr(settings, "ARTIFACT_ANALYZER_FILES_ENABLED", False),
            getattr(settings, "ARTIFACT_ANALYZER_FILES_USERS", None),
            user_id,
        )
    except Exception:  # noqa: BLE001
        return False


def render_prior_coverage(handoff: Mapping[str, Any], completion: bool = False) -> str:
    """The block's text; ``completion`` swaps in the reminder-rule header."""
    parts = [_COMPLETION_HEADER if completion else _HEADER]
    restatement = str(handoff.get("restatement") or "").strip()
    if restatement:
        parts.append(f"The question, with every fact established:\n{restatement}")
    covered = [
        f"- «{q.get('text', '')}» ({q.get('source_name', '')})"
        for q in handoff.get("covered_quotes") or []
    ]
    if covered:
        parts.append("Already established:\n" + "\n".join(covered))
    missing = [f"- {m}" for m in handoff.get("missing") or []]
    if missing:
        parts.append("Still needed:\n" + "\n".join(missing))
    return "\n\n".join(parts)
