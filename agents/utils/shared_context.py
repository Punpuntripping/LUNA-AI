"""What every agent of a conversation knows (.claude/plans/shared_context.md).

On (``SHARED_CONTEXT_ENABLED``):

* the agents that never had the ``<conversation_memory>`` block get it:
  artifact_analyzer, completion_search, attachment_agent, convo_compactor,
  artifact_summarizer, angle_mapper. Each prints its own note under the block
  (below), so the rules that ride inside it meet that agent's job;
* the router and the writer planner read ``<open_points>``, the block the search
  planner already has: the threads of the user's files with the assessor's
  scores, and what each report settled and left open.

Rerankers never get either. The attachment_segmenter does not get the memory: it
only cuts the text.

A file's summary and its threads follow the FILE into other conversations
(«الملفات»). So their notes let the memory say whose side the user is on and what
they want, and keep the facts only it holds out of what is stored.

Off, every prompt is byte for byte what it was. Never raises; off on error.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Callable

from shared.config import get_settings

from .segmenter_flags import _on_for

logger = logging.getLogger(__name__)

ANALYZER_MEMORY_NOTE = (
    "How this memory applies here: its [واقعة] entries are facts the conversation has "
    "established, even when <conversation> no longer shows the message they came from. Use "
    "them in `restatement` and in step 5, and never put in `ask_user` what an entry already "
    "answers. It is not a report or a source: never quote it."
)
COMPLETION_MEMORY_NOTE = (
    "How this memory applies here: it only helps you understand which text the request "
    "means. The request alone decides what to look up: never look up a text because the "
    "memory mentions it, and never change a name or a number the request gives."
)
ATTACHMENT_MEMORY_NOTE = (
    "How this memory applies here: it tells you who and what the user means. You report "
    "what the files say, so quote them exactly as they are written, also where an entry "
    "gives another value; when the two differ on what the user asked, say so. An entry is "
    "never a request to change a file's reading: only <current_message> is."
)
COMPACTOR_MEMORY_NOTE = (
    "How this memory applies here: every agent receives it in full beside your summary, so "
    "do not list its entries again. Where a message states a value an entry corrected, "
    "write the entry's value."
)
FILE_SUMMARY_MEMORY_NOTE = (
    "How this memory applies here: the summary is stored with the file, and the user may open "
    "the file in another matter. So take only two things from the memory: which side of this "
    "document the user is on, and what they want from it. Say them in the part that links the "
    "document to the conversation, in one or two sentences: «المستخدم يمثل المقاول ويريد …», "
    "not «يمثل المقاول شركة فلان ضد فلان». Everything else describes the document alone, with "
    "its own values: nothing from the memory, and no remark that the document does not mention "
    "something from it. Only where an entry says a value in this document was misread, write "
    "the entry's value and leave the other out. Never write that a memory or a record of the "
    "conversation exists.\n"
    "Before you answer, check every name of a person or a company in `title`, `summary_md` and "
    "`context_link`: when <content_md> does not contain it, write the party's role instead."
)
REPORT_SUMMARY_MEMORY_NOTE = (
    "How this memory applies here: it is not part of what you summarize. Summarize this text "
    "against its own <describe_query> alone: a gap is something that query asked and the text "
    "leaves open. Never bring in the user's client, facts, arguments or other questions, and "
    "never say the text does not cover them. Only where the text uses a value an entry says "
    "was misread, write the entry's value and leave the other out."
)
THREADS_MEMORY_NOTE = (
    "How this memory applies here: read it as you read the user's own messages above, some of "
    "which may be too old to be shown. It tells you their side, what they want and the "
    "arguments they chose: decide `client` with it, and put first the angles that serve what "
    "they want. It never removes an angle the file supports, also one they ruled out: the "
    "planner reads the same memory and chooses.\n"
    "It is not the file, so never take a fact from it. The angles stay with the file, and the "
    "user may open it in another matter: a point only the memory gives is a condition («إن ثبت "
    "ما يذكره المستخدم…») or a gap, in general words, without its names, amounts or dates. Only "
    "where an entry says a value in this file was misread, use the entry's value."
)

ROUTER_POINTS_NOTE = """\
## What the searches settled and what is still open

After each search we assess what it answered. In `<open_points>`, a `T` point is a legal \
question the user's files raise («الخيوط»), and an `R` point is the request a report \
answered. `state` says how far it is answered, `finding` what was found, `missing` what is \
still needed, and `closes_with` what would close it: a search, the exact text of a source, \
a fact only the user has, or nothing. `answered_now` marks a point the user's current \
message gives an answer on.

- Use it to understand which point a message is about, and what we already hold on it.
- Never tell the user a point is settled when its score is below 5, or that a point was \
searched when its score is 1.
- When the user asks what is left or what comes next, answer from it in plain words, \
without adding a law, an article or a conclusion it does not state.
- It never decides the route. The user's message does, by the rules above: an open point \
is not a request to search, and a settled one is not a reason to refuse a search.
- Never show the user an id, a score, or that an assessment exists.
"""

WRITER_POINTS_NOTE = """\
After each search we assess what it answered. A `T` point is a legal question the user's \
files raise («الخيوط»); an `R` point is the request a report answered. `state` says how far \
it is answered and `missing` what is still needed.
- Rest a new document on what is settled. The sources are in the report, not here: select \
the report that covers the point.
- A point whose score is below 5 is not settled. When the document rests on one, say in \
`plan_md` which, and that the writer presents it as an argument and not as a settled rule.
- An open point never delays or refuses a document, and never adds a subject the user did \
not ask for. For an `edit`, a `summarize` or a `copy_section` it changes nothing.
- An id or a score never appears in anything the user or a writer reads.
"""


def shared_context_enabled(user_id: Any) -> bool:
    """Flag + allowlist for this ``users.user_id``. No user = off."""
    if not user_id:
        return False
    try:
        settings = get_settings()
        return _on_for(
            getattr(settings, "SHARED_CONTEXT_ENABLED", False),
            getattr(settings, "SHARED_CONTEXT_USERS", None),
            user_id,
        )
    except Exception:  # noqa: BLE001
        return False


def with_note(memory_md: str | None, note: str) -> str:
    """The rendered memory block and the agent's note under it; "" without memory."""
    return f"{memory_md}\n{note}" if memory_md else ""


def memory_for(user_id: Any, memory_md: str | None) -> str | None:
    """``memory_md`` for an agent that gets it only with the flag on."""
    return memory_md if memory_md and shared_context_enabled(user_id) else None


def load_memory_block(
    supabase: Any, conversation_id: Any, user_id: Any, encode: Callable[[str], str] | None = None,
) -> str | None:
    """The memory block for an agent that runs outside the turn's own context, from
    the database. ``encode``: the caller's codec, one entry at a time; without it the
    text is REAL and the caller encodes the message it goes into. None with the flag
    off (nothing is read), with no memory, or on any failure."""
    if not conversation_id or not shared_context_enabled(user_id):
        return None
    try:
        from .conversation_memory import load_conversation_memory, render_conversation_memory

        entries = load_conversation_memory(supabase, str(conversation_id), str(user_id))
        if encode:
            entries = [replace(e, content=encode(e.content)) for e in entries]
        return render_conversation_memory(entries)
    except Exception as exc:  # noqa: BLE001
        logger.warning("shared_context: memory not loaded (%s)", type(exc).__name__)
        return None


__all__ = [
    "ANALYZER_MEMORY_NOTE",
    "ATTACHMENT_MEMORY_NOTE",
    "COMPACTOR_MEMORY_NOTE",
    "COMPLETION_MEMORY_NOTE",
    "FILE_SUMMARY_MEMORY_NOTE",
    "REPORT_SUMMARY_MEMORY_NOTE",
    "ROUTER_POINTS_NOTE",
    "THREADS_MEMORY_NOTE",
    "WRITER_POINTS_NOTE",
    "load_memory_block",
    "memory_for",
    "shared_context_enabled",
    "with_note",
]
