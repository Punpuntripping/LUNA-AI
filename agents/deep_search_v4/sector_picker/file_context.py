"""What the sector_picker knows about the user's attached files (owner 2026-12-07).

The picker never reads a file's text. Before this module it saw nothing of the
files at all: ``planner_brief`` is empty by default and must not retell a forwarded
document, so «حلّل العقد المرفق» reached the picker with no subject, and it either
returned ``null`` or guessed a sector, which could cut the governing law out of the
pool. It now gets two short views of the documents the expanders receive:

- ``case_documents`` — each document's heading and summary (the expanders' own
  summary; never the full text). Built by the orchestrator with
  ``build_case_document_blocks(docs, [])`` from the already-encoded
  ``attached_items``.
- ``file_threads`` — the files' «الخيوط»: one line per angle of their stored angle
  map, ``title — سؤال البحث: legal_question``. Read here (:func:`load_file_threads`).

Under «بحث شامل» each search's ``planner_brief`` already carries its own threads in
full, so the orchestrator does not read the map there.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Any

logger = logging.getLogger(__name__)

#: At most this many thread lines reach the picker (a map holds ~6–13 angles).
MAX_THREAD_LINES = 30


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def thread_line(angle: dict) -> str:
    """``- title — سؤال البحث: legal_question``; ``""`` when the angle has neither."""
    title = _one_line(angle.get("title"))
    question = _one_line(angle.get("legal_question"))
    if title and question:
        return f"- {title} — سؤال البحث: {question}"
    if title or question:
        return f"- {title or question}"
    return ""


def read_thread_lines(supabase: Any, item_ids: Sequence[str]) -> list[str]:
    """Sync. The thread lines of every angle map holding one of ``item_ids`` — each
    map once, angles in ``seq`` order; a «الملفات» copy with no map of its own uses
    the map its file carries. REAL text (the caller encodes). Never raises."""
    from agents.memory.angle_mapper.library import load_carried_angle_map
    from agents.memory.angle_mapper.store import load_angle_map_for_item

    lines: list[str] = []
    seen_maps: set[str] = set()
    covered: set[str] = set()
    try:
        for item_id in dict.fromkeys(str(i) for i in item_ids if i):
            if item_id in covered:
                continue
            stored = load_angle_map_for_item(supabase, item_id) or load_carried_angle_map(
                supabase, item_id
            )
            covered.add(item_id)
            if not stored:
                continue
            covered |= {str(i.get("item_id") or "") for i in stored.get("items") or []}
            map_id = str((stored.get("map") or {}).get("map_id") or "")
            if map_id in seen_maps:
                continue
            seen_maps.add(map_id)
            for angle in stored.get("angles") or []:
                line = thread_line(angle)
                if line:
                    lines.append(line)
    except Exception as exc:  # noqa: BLE001 - no threads is a valid state for the picker
        logger.warning("sector_picker: reading file threads failed (%s)", type(exc).__name__)
    return lines[:MAX_THREAD_LINES]


async def load_file_threads(
    supabase: Any, item_ids: Sequence[str], *, user_id: str
) -> list[str]:
    """The thread lines of ``item_ids``, encoded with the turn codec (وضع السرية);
    any fake minted on the way is persisted before the picker reads it. ``[]`` when
    there is no map or on any failure. Never raises (except cancellation)."""
    if not item_ids:
        return []
    lines = await asyncio.to_thread(read_thread_lines, supabase, list(item_ids))
    if not lines:
        return []
    try:
        from backend.app.services.masking_service import (
            active_codec,
            encode_active,
            persist_new_mappings,
        )

        lines = [encode_active(line) for line in lines]
        # On the loop, not in a thread: the flush advances the codec's watermark,
        # and a fake another encoder minted mid-flush would be skipped for good.
        persist_new_mappings(supabase, user_id, active_codec())
    except Exception as exc:  # noqa: BLE001 - no threads rather than unmasked ones
        logger.warning("sector_picker: encoding file threads failed (%s)", type(exc).__name__)
        return []
    return lines


__all__ = ["MAX_THREAD_LINES", "load_file_threads", "read_thread_lines", "thread_line"]
