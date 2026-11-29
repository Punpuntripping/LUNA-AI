"""The shared demo conversations — «محادثة تجريبية» and «محادثة تجريبية — البحث الشامل».

A small, FIXED set of conversations, each owned by one account, that EVERY
account is allowed to read. They are the fixtures the product tours run on — a
real chat, real workspace items, real references, a real attachment:

* ``"workspace"`` — the original tour (``.claude/plans/demo_conversation_product_tour.md``).
* ``"shamil"``    — the «البحث الشامل» tour (``.claude/plans/shamil_demo_tour.md``):
  an attachment with its sections, the pinned texts, an angle map, three
  reports and the merged one. Inside it EVERYTHING is open to every viewer
  (owner, 2026-11-28): sources, sections, threads, file chips, pins, the PDF.

Why this module can be a few constants and pure predicates
-----------------------------------------------------------
The backend runs on ``SUPABASE_SERVICE_KEY`` (``shared/db/client.py``) and
therefore bypasses RLS entirely; ownership is enforced in Python, by the
``.eq("user_id", …)`` filters scattered through the service layer. Sharing these
conversations with every account is consequently a pure service-layer allowance:
no RLS migration, no schema change, no new column.

The allowance is **read-only, and deliberately narrow**:

* It is applied at named READ call sites only. A helper that a POST/PATCH/DELETE
  handler uses as its ownership gate either does not carry it, or every one of
  its write callers was re-checked and still refuses a non-owner (see
  ``workspace_service.get_workspace_item``). Every write keeps its
  ``.eq("user_id", …)`` filter.
* It is keyed on these hardcoded ids and NOTHING else. For a workspace item the
  conversation id is read off the DATABASE ROW (``is_demo_row``), never off the
  request. There is no ``?demo=true`` query param, no ``X-Demo`` header, no
  request-body flag, and there must never be one: the free-source-reveal branch
  in ``api/workspace.py::get_reference_source`` sits above ``resolve_access``,
  so a caller-supplied predicate there would re-open the exact metering bypass
  migration 104 was written to close.
* Because every write into a conversation goes through the STRICT
  ``verify_conversation_ownership``, only a demo's owner can add rows to it —
  and anything the owner adds there becomes readable by everybody. The demo
  owners' accounts must never use these conversations for anything private.

Constants, not env vars
-----------------------
An env var would have to be set identically on both Railway services. When it
drifts, the tour silently becomes a 404 for everybody — the same failure shape
already lived through with ``ISR_BAKE_SECRET``. A literal in the repo cannot
drift.

The one switch: who sees «البحث الشامل»
---------------------------------------
The ids stay constants. WHO besides its owner may read the «البحث الشامل» demo
is a backend-only rollout switch (owner 2026-11-28, "ship it to the test
account"): ``SHAMIL_DEMO_ENABLED`` + ``SHAMIL_DEMO_USERS`` (comma-separated
``users.user_id``; empty = everyone). Off — the default — it is shared with
nobody: its owner (the test account) still has it as their own conversation,
with ``demo_key`` and so with its tour, and every other account sees exactly
what it saw before. ``demo_shared_with`` is that rule; every read site that lets
a NON-owner in asks it. The original demo is not behind the switch.

Plan gates: open in «البحث الشامل» only
---------------------------------------
Inside the «البحث الشامل» demo everything is open whatever the viewer's plan
(sources, references, the quotes behind [n]) — ``is_open_demo_row`` /
``is_open_demo_conversation``. The original demo keeps the paid-only gates it
has had since 2026-11-25: a free plan sees its references locked, as before.
"""
from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal, Optional

from shared.config import get_settings

DemoKey = Literal["workspace", "shamil"]

# The original demo. Owned by xl0rch@gmail.com, who keeps seeing it as an
# ordinary conversation of their own.
DEMO_CONVERSATION_ID = "f4804262-da8c-45eb-87c2-911025377d13"

# The one workspace item inside it that the original tour opens: wi_seq=1, kind
# ``agent_search``, subtype ``legal_synthesis``. Its reference reveals are free.
# Kept for the old fixture; ``is_demo_row`` covers it through its conversation too.
DEMO_ITEM_ID = "ac478719-4897-48ee-a844-30bbb482da27"

# «محادثة تجريبية — البحث الشامل». Owned by the test account
# 32c10d30-9d2a-4d50-966a-f397c1e3efae.
SHAMIL_DEMO_CONVERSATION_ID = "eec19452-5efc-4953-9587-322c12194342"

#: Every demo conversation → the tour script that runs on it (``demo_key`` on the
#: conversation payloads). The ORDER is the sidebar order for a non-owner: the
#: «البحث الشامل» demo first, then the original one. Read-only at runtime.
DEMO_CONVERSATIONS: Mapping[str, DemoKey] = MappingProxyType({
    SHAMIL_DEMO_CONVERSATION_ID: "shamil",
    DEMO_CONVERSATION_ID: "workspace",
})


def _norm(value: Any) -> str:
    """Case-insensitive UUID spelling of ``value`` ('' for nothing).

    A UUID can legitimately arrive from the URL path in upper case; Postgres
    would match it, so the predicates must too, or the allowance would depend on
    how the client happened to spell the same id. The result is only ever
    compared against the module constants above — never against anything the
    caller chose.
    """
    if value is None:
        return ""
    return str(value).strip().lower()


def demo_key(conversation_id: Any) -> Optional[DemoKey]:
    """The tour script of this demo conversation, or ``None`` for any other."""
    return DEMO_CONVERSATIONS.get(_norm(conversation_id))


def is_demo_conversation(conversation_id: Any) -> bool:
    """True when this is one of the shared demo conversations."""
    return demo_key(conversation_id) is not None


def is_demo_item(item_id: Any) -> bool:
    """True when this is THE original demo workspace item."""
    return bool(item_id) and _norm(item_id) == DEMO_ITEM_ID


def is_demo_row(row: Optional[Mapping[str, Any]]) -> bool:
    """True when a ``workspace_items`` row belongs to a demo.

    Same rule as ``wi_preview_service._is_demo``: the original demo item, or any
    item whose ``conversation_id`` is a demo conversation. Pass the row AS READ
    FROM THE DATABASE — the conversation id must come from the stored row, never
    from the request.
    """
    if not row:
        return False
    return is_demo_item(row.get("item_id")) or is_demo_conversation(row.get("conversation_id"))


#: The demos inside which the plan gates are lifted for every viewer (sources,
#: references, the quotes behind [n]). The original demo is NOT one of them.
OPEN_DEMO_KEYS: frozenset[str] = frozenset({"shamil"})

#: The demos behind the rollout switch: key → (ENABLED field, USERS field).
_SWITCHED: Mapping[str, tuple[str, str]] = MappingProxyType({
    "shamil": ("SHAMIL_DEMO_ENABLED", "SHAMIL_DEMO_USERS"),
})


def _switch_on_for(key: str, viewer_id: Any) -> bool:
    """The rollout switch of demo ``key`` lets ``viewer_id`` in: the flag is on,
    and either no allowlist is set or the viewer is on it. Never raises; off on
    any error (fail closed: the demo is then simply not shared)."""
    fields = _SWITCHED.get(key)
    if fields is None:
        return True
    try:
        settings = get_settings()
        if not getattr(settings, fields[0], False):
            return False
        users = {u.strip() for u in str(getattr(settings, fields[1], None) or "").split(",") if u.strip()}
        return not users or _norm(viewer_id) in {u.lower() for u in users}
    except Exception:  # noqa: BLE001 — off on error
        return False


def demo_shared_with(conversation_id: Any, viewer_id: Any) -> bool:
    """A NON-owner ``viewer_id`` (a ``users.user_id``) may read this demo
    conversation and its rows right now. ``False`` for anything that is not a
    demo. The owner never needs it: their own reads are owner-scoped."""
    key = demo_key(conversation_id)
    return key is not None and _switch_on_for(key, viewer_id)


def is_demo_row_for(row: Optional[Mapping[str, Any]], viewer_id: Any) -> bool:
    """``is_demo_row`` limited to the demos shared with ``viewer_id`` — the rule
    of every read probe that lets a non-owner see a row. Same input contract:
    the row AS READ FROM THE DATABASE."""
    if not row:
        return False
    return is_demo_item(row.get("item_id")) or demo_shared_with(row.get("conversation_id"), viewer_id)


def is_open_demo_conversation(conversation_id: Any) -> bool:
    """Plan gates are lifted in this conversation (``OPEN_DEMO_KEYS``)."""
    return demo_key(conversation_id) in OPEN_DEMO_KEYS


def is_open_demo_row(row: Optional[Mapping[str, Any]]) -> bool:
    """Plan gates are lifted on this stored row: its own ``conversation_id`` is
    an open demo. Ask it only of a row the caller was already allowed to read."""
    return bool(row) and is_open_demo_conversation(row.get("conversation_id"))


__all__ = [
    "DEMO_CONVERSATIONS",
    "DEMO_CONVERSATION_ID",
    "DEMO_ITEM_ID",
    "SHAMIL_DEMO_CONVERSATION_ID",
    "DemoKey",
    "OPEN_DEMO_KEYS",
    "demo_key",
    "demo_shared_with",
    "is_demo_conversation",
    "is_demo_item",
    "is_demo_row",
    "is_demo_row_for",
    "is_open_demo_conversation",
    "is_open_demo_row",
]
