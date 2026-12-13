"""البحث أولاً — a new user's document request goes to deep_search first.

Product owner, 2026-12-13: assume a first-time user knows nothing about what
ريحان can do. Until they have seen a search, a request to draft, review,
improve or edit a legal document (a memo, a pleading, a contract, a letter…)
does not go to the writer: it goes straight to deep_search on that document's
subject, and the search reply offers the draft as the next step.

* **Who is new** — a user who owns no ``agent_search`` and no ``agent_writing``
  workspace item, deleted ones included (they have still seen one). Those rows
  are written only when a search or a draft actually finishes (``content_md`` is
  required for them), so a search that paused or failed does not use the rule
  up, and a «مرحبا» or a pricing question first does not either.
* **Router** — :data:`ROUTER_BLOCK` replaces the search-then-write proposal for
  this user; its output validator sends a ``writing`` dispatch back, and turns
  it into deep_search itself if the model insists (``router.py``);
  ``edit_artifact`` is withheld (``tool_repository/handback_guard.py``).
* **Not covered** — a summary of a file (writing, subtype ``summary``), finding
  a passage in the user's own file, a question about ريحان, a greeting, and a
  lookup of one named source all route as before (owner, same day).
* **Search reply** — :data:`RESPONDER_NOTE` tells whichever responder writes
  the deep_search chat bubble to end on the draft as the next step, when the
  user's message asked for a document.

Failure policy: every lookup degrades to "not new" — today's routing.
"""
from __future__ import annotations

import logging
from typing import Any

from shared.config import get_settings

logger = logging.getLogger(__name__)

#: Owning one of these ends the rule: the user has seen a search or a draft.
SEEN_KINDS: tuple[str, ...] = ("agent_search", "agent_writing")

#: The one writing subtype a new user keeps: a summary of a file is not a
#: drafting request (owner, 2026-12-13).
KEPT_WRITING_SUBTYPES: frozenset[str] = frozenset({"summary"})


def search_first_enabled() -> bool:
    """The kill switch (``SEARCH_FIRST_ENABLED``). Never raises; off on error."""
    try:
        return bool(getattr(get_settings(), "SEARCH_FIRST_ENABLED", False))
    except Exception:  # noqa: BLE001
        return False


def is_search_newcomer(supabase: Any, user_id: str | None) -> bool:
    """True when the rule applies to this user: on, and no search or draft yet.

    One indexed read (``workspace_items.user_id``). Never raises: any error
    means False, and the user is routed exactly as before.
    """
    if not user_id or not search_first_enabled():
        return False
    try:
        rows = (
            supabase.table("workspace_items")
            .select("item_id")
            .eq("user_id", user_id)
            .in_("kind", list(SEEN_KINDS))
            .limit(1)
            .execute()
        )
        return not (getattr(rows, "data", None) or [])
    except Exception as e:  # noqa: BLE001
        logger.warning("is_search_newcomer failed (routing as usual): %s", e)
        return False


def keeps_writing(subtype: str | None) -> bool:
    """A writing dispatch a new user still gets: a file summary."""
    return (subtype or "").strip().lower() in KEPT_WRITING_SUBTYPES


# ── The router's block ────────────────────────────────────────────────────────

ROUTER_BLOCK = """\
## This user has not seen a search yet — search first (mandatory)
This user has never received a search report or a draft from ريحان, so they do not know yet what it can do. Their first document goes through a search. For this user, this section replaces «Workflow guidance: search then write» and the writing route:
- A request to **draft, write, prepare, review, improve, correct or edit a legal document** — a memo, a pleading, a statement of claim, an objection, a contract, a letter — whether they describe it, paste it, or attach it as a file → `DispatchAgent(agent_family="deep_search")` **now**, with their file(s) or pasted text in `attached_wis`. The search covers the law and the rulings that document needs; the draft comes after it. Do not route `writing`, do not call `edit_artifact`, and do not propose the search and wait for a yes — the search IS the first step.
  * «اكتب لي لائحة اعتراضية على الحكم المرفق» · «راجع العقد المرفق وعدّل البنود» · «حسّن صياغة هذه المذكرة: …» · «أبغى مذكرة رد على دعوى المدعي» with the claim attached → all deep_search.
  * After `save_memo` pins a pasted draft, the same: dispatch deep_search with the pinned «WI-N» attached.
  * `task_label` describes the document's subject, as usual.
- **Nothing to search on** — no file, no pasted text, and no facts or legal subject in the message («تقدر تكتب لي لائحة اعتراضية؟»، «أبغى أعدل مذكرتي») → one short `ChatResponse` asking for the file or the facts, saying you will start by searching the law around it and then write it. When they send it, dispatch deep_search right away, without asking again.
- Everything else routes as usual: a greeting, a question about ريحان, a request to **summarize** a file (writing, subtype "summary"), finding a passage in their own file, a lookup of one named source, an ordinary legal question.
"""


def render_router_block(on: bool) -> str:
    """The router's instruction for this turn; ``""`` when the rule is off."""
    return ROUTER_BLOCK if on else ""


#: The validator's retry text when the model routes writing anyway.
ROUTER_RETRY = (
    "This user has not seen a search yet (section «This user has not seen a "
    "search yet — search first»). A request to draft, review or edit a legal "
    "document goes to deep_search first: emit DispatchAgent with "
    "agent_family=\"deep_search\", the same task_label, and the user's files or "
    "pinned text in attached_wis. Only a summary of a file stays writing "
    "(subtype \"summary\")."
)


# ── The search reply's note ───────────────────────────────────────────────────

RESPONDER_NOTE = """\
## This is the user's first search, and they may have asked for a document
This user had never received a search or a draft from ريحان before this turn. If their message asked for a document — to draft, write, review, improve, correct or edit a memo, a pleading, a contract, a letter — this search is the first step toward it:
- End the chat message with one short sentence saying the next step is writing that document on these results, naming it the way they did (e.g. «والخطوة التالية: أكتب لك اللائحة الاعتراضية بناءً على هذه النتائج.»).
- Include a `draft` next step whose prompt asks for that document in the user's words («اكتب لي اللائحة الاعتراضية بناءً على نتائج البحث»), even if your other rules would skip the draft rung.
If they asked an ordinary legal question rather than for a document, ignore this section entirely.
"""


def render_responder_note(on: bool) -> str | None:
    """The deep_search responder's note; None when the rule is off."""
    return RESPONDER_NOTE if on else None


__all__ = [
    "KEPT_WRITING_SUBTYPES",
    "RESPONDER_NOTE",
    "ROUTER_BLOCK",
    "ROUTER_RETRY",
    "SEEN_KINDS",
    "is_search_newcomer",
    "keeps_writing",
    "render_responder_note",
    "render_router_block",
    "search_first_enabled",
]
