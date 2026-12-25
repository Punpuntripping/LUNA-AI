"""The conversation's threads — the angles of its files' maps — as the assessor sees
them (.claude/plans/search_assessor_threads.md §3, §8.2).

A conversation's threads = the angles of the fresh map of each of its attachments,
in the order the files came: the map an attachment is a member of, or, for a
«الملفات» copy with no map of its own, the map its file carries
(``angle_mapper.library.load_carried_angle_map``, the same lookup «بحث شامل» uses).
Threads are numbered T1, T2 … across the maps. A thread's identity is
``(map_id, seq)`` — that is the ``conversation_threads`` key.

A thread with no row yet is at score 1 (D1: the mapper made it, nothing searched
it). Rows are written by the assessor only (``store.py``).

Everything here returns REAL text; the runner encodes before the model reads it.
Reads go to a thread (sync supabase client). Nothing raises: a failed read = no
threads, the assessment still scores the request.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Mapping, Sequence

from .models import ThreadCard

logger = logging.getLogger(__name__)

#: A conversation rarely has more than a handful of attachments.
_MAX_ATTACHMENTS = 50
#: Maps loaded side by side (:func:`conversation_maps`).
_MAP_WORKERS = 4


def _data(resp: Any) -> list[dict]:
    return list(getattr(resp, "data", None) or [])


def conversation_attachments(supabase: Any, conversation_id: str, user_id: str) -> list[dict]:
    """The conversation's live attachments (``item_id, title, summary``), oldest first.
    Title and summary come from the FILE when the «الملفات» read switch is on
    (``shared.files.store``: ``with_file_id`` + ``overlay_files``), as every
    attachment reader does. The filter on both ids is the scope enforcement: this
    client is ``service_role``."""
    from shared.files import store as files_store

    try:
        columns = files_store.with_file_id("item_id, title, summary, created_at", user_id=user_id, supabase=supabase)
        rows = _data(
            supabase.table("workspace_items")
            .select(columns)
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .eq("kind", "attachment")
            .is_("deleted_at", "null")
            .order("created_at")
            .limit(_MAX_ATTACHMENTS)
            .execute()
        )
        return files_store.overlay_files(supabase, rows, user_id=user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: attachments read failed (%s)", type(exc).__name__)
        return []


def conversation_maps(supabase: Any, item_ids: Sequence[str], *, user_id: str) -> list[dict]:
    """The fresh maps of ``item_ids`` (``store.load_angle_map_for_item`` shape), one per
    map, in the order their first member appears. A map of another user is dropped.

    Loading one map takes a dozen small reads, so separate maps load side by side
    (:data:`_MAP_WORKERS`), and files with no map are not asked for at all."""
    from agents.memory.angle_mapper.library import group_by_map, load_carried_angle_map
    from agents.memory.angle_mapper.store import load_fresh_angle_map_for_item

    ids = list(item_ids)

    def load(group: list[str]) -> list[tuple[int, dict]]:
        """(position of the item that gave it, map), for one group's items in order."""
        found: list[tuple[int, dict]] = []
        covered: set[str] = set()
        for item_id in group:
            if item_id in covered:
                continue
            stored = load_fresh_angle_map_for_item(supabase, item_id) or load_carried_angle_map(supabase, item_id)
            row = (stored or {}).get("map") or {}
            if not row.get("map_id") or str(row.get("user_id") or "") != str(user_id):
                continue
            covered |= {str(i.get("item_id") or "") for i in stored.get("items") or []}
            found.append((ids.index(item_id), stored))
        return found

    groups = group_by_map(supabase, ids, user_id=user_id) if len(ids) > 1 else None
    if groups is None:
        groups = [ids]  # one by one, as a failed or needless grouping leaves it
    if len(groups) > 1:
        with ThreadPoolExecutor(max_workers=min(_MAP_WORKERS, len(groups))) as pool:
            found = [pair for part in pool.map(load, groups) for pair in part]
    else:
        found = [pair for group in groups for pair in load(group)]

    maps: dict[str, dict] = {}
    for _, stored in sorted(found, key=lambda pair: pair[0]):
        maps.setdefault(str(stored["map"]["map_id"]), stored)
    return list(maps.values())


def side_label(angle: Mapping[str, Any], client: Mapping[str, Any] | None) -> str:
    """«لصالح الموكّل» when the angle serves the client's side, «لصالح {party}»
    otherwise; the party alone when the client's side is unknown."""
    for_side = str(angle.get("for_side") or "").strip()
    party = str(angle.get("for_party") or "").strip()
    client_side = str((client or {}).get("side") or "").strip()
    if for_side and client_side and client_side != "unknown":
        return "لصالح الموكّل" if for_side == client_side else f"لصالح {party or for_side}"
    return f"لصالح {party}" if party else ""


def thread_cards(maps: Sequence[Mapping[str, Any]], rows: Mapping[tuple[str, int], Mapping[str, Any]]) -> list[ThreadCard]:
    """T1… across ``maps`` (angles by seq), each with its current row's score and lean
    (score 1 when it has no row)."""
    cards: list[ThreadCard] = []
    for stored in maps:
        row = stored.get("map") or {}
        map_id = str(row.get("map_id") or "")
        client = row.get("client") or {}
        for a in sorted(stored.get("angles") or [], key=lambda x: int(x.get("seq") or 0)):
            seq = int(a.get("seq") or 0)
            current = rows.get((map_id, seq)) or {}
            cards.append(ThreadCard(
                id=f"T{len(cards) + 1}",
                map_id=map_id,
                seq=seq,
                title=str(a.get("title") or ""),
                kind=str(a.get("kind") or ""),
                side=side_label(a, client),
                argument=str(a.get("argument") or ""),
                legal_question=str(a.get("legal_question") or ""),
                weakness=str(a.get("weakness") or ""),
                ocr_suspect=bool(a.get("ocr_suspect")),
                score=int(current.get("score") or 1),
                lean=str(current.get("lean") or ""),
            ))
    return cards


def load_threads(supabase: Any, conversation_id: str, user_id: str) -> tuple[list[ThreadCard], list[dict]]:
    """``(threads, attachments)`` of the conversation — the attachments carry the
    summaries the assessor reads. Never raises (``([], [])`` on failure)."""
    from .store import load_thread_rows

    try:
        attachments = conversation_attachments(supabase, conversation_id, user_id)
        ids = [str(a.get("item_id") or "") for a in attachments if a.get("item_id")]
        maps = conversation_maps(supabase, ids, user_id=user_id) if ids else []
        rows = load_thread_rows(supabase, conversation_id, user_id) if maps else {}
        return thread_cards(maps, rows), attachments
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: threads read failed (%s)", type(exc).__name__)
        return [], []


__all__ = [
    "conversation_attachments",
    "conversation_maps",
    "load_threads",
    "side_label",
    "thread_cards",
]
