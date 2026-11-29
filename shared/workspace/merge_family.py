"""A merged «بحث شامل» answer and the reports it merged — one family, one code-written line each.

The extended search publishes each of its searches as an ordinary report
(``kind='agent_search'``), then the merger publishes ONE more ``agent_search``
item whose ``metadata.subtype`` is ``"extended_synthesis"`` and whose
``metadata.children`` lists the reports' item ids
(``agents/deep_search_v4/extended_merger/publisher.py``). Nothing else marks the
relation: every listing shows the four items as four independent reports, and the
summarizer writes each summary from the body alone.

This module turns that metadata into one fixed Arabic line per family member, so
every agent that lists workspace items (router, planners, responder, writer
planner, writer, analyzer) reads the same relation, written by code — never by a
model, never lost to a summary cut (callers put it FIRST):

* the merged item: «〔[نظام] «بحث شامل»: جواب واحد يدمج التقارير WI-3، WI-4، WI-5 — هي مصادره.〕»
* each report:     «〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-4، WI-5 في الجواب المدمج WI-6.〕»

Only live members count: a deleted report, or one with no ``wi_seq``, is left
out of every line; a family whose merged item has no ``wi_seq`` gets no lines
(an unresolvable label must never reach a model).

The SAME line also names the user's files a report cited (its ``[F1·S7]`` tags,
stored in ``workspace_item_file_refs`` — the summarizer drops the tags, so no
summary says it): «… استند إلى الملف WI-1.» at the end of a member's line, or
«〔[نظام] استند إلى الملف WI-1.〕» alone for any other report («الملفات WI-1، WI-2»
for several). A file counts only while it is a live item of the conversation
with a ``wi_seq`` (:func:`load_cited_files`). One line per item, so
:func:`with_family_line` / :func:`strip_family_line` and every "family line" name
in the callers cover the file part too.

Pure functions except :func:`load_family_rows` / :func:`load_family_lines` /
:func:`load_cited_files` / :func:`listing_lines` (reads that never raise).
"""
from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from shared.workspace.file_refs import FILE_REFS_TABLE

logger = logging.getLogger(__name__)

MERGED_SUBTYPE = "extended_synthesis"

#: The columns :func:`families_from_rows` reads, for a caller's own select.
#: ``subtype`` / ``children`` come out of ``metadata`` so no caller needs the
#: whole (large) metadata just for this.
FAMILY_COLUMNS = "item_id, wi_seq, subtype:metadata->>subtype, children:metadata->children"

_SEP = "، "


@dataclass(frozen=True)
class Family:
    """One merged item and its live reports, in the merger's report order."""

    merged_id: str
    merged_seq: int
    child_ids: tuple[str, ...]
    child_seqs: tuple[int, ...]

    def member_ids(self) -> tuple[str, ...]:
        return (self.merged_id, *self.child_ids)


def _subtype(row: Mapping[str, Any]) -> str:
    sub = row.get("subtype")
    if sub is None:
        md = row.get("metadata")
        sub = md.get("subtype") if isinstance(md, Mapping) else None
    return str(sub or "")


def _children(row: Mapping[str, Any]) -> list[str]:
    raw = row.get("children")
    if raw is None:
        md = row.get("metadata")
        raw = md.get("children") if isinstance(md, Mapping) else None
    if isinstance(raw, str):  # a JSON column some clients hand back as text
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for c in raw:
        cid = str(c or "").strip()
        if cid and cid not in out:
            out.append(cid)
    return out


def _as_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _seq(row: Mapping[str, Any]) -> int | None:
    return _as_int(row.get("wi_seq"))


def is_merged(row: Mapping[str, Any]) -> bool:
    """True for the merged «بحث شامل» answer (``metadata.subtype`` = extended_synthesis)."""
    return _subtype(row) == MERGED_SUBTYPE


def families_from_rows(rows: Iterable[Mapping[str, Any]]) -> list[Family]:
    """Every family whose merged item is in ``rows``, children resolved from ``rows``.

    ``rows`` carry ``item_id`` + ``wi_seq`` and either ``subtype`` / ``children``
    (:data:`FAMILY_COLUMNS`) or a ``metadata`` dict. A child id with no live row
    in ``rows`` is dropped. A merged item with no ``wi_seq``, or with no live
    child left, makes no family.
    """
    rows = [r for r in rows or [] if isinstance(r, Mapping) and r.get("item_id")]
    seq_of = {str(r["item_id"]): _seq(r) for r in rows}
    families: list[Family] = []
    for row in rows:
        if not is_merged(row):
            continue
        merged_seq = _seq(row)
        if merged_seq is None:
            continue
        merged_id = str(row["item_id"])
        kids = [
            (cid, seq_of[cid]) for cid in _children(row)
            if cid != merged_id and seq_of.get(cid) is not None
        ]
        if not kids:
            continue
        families.append(Family(
            merged_id=merged_id,
            merged_seq=merged_seq,
            child_ids=tuple(c for c, _ in kids),
            child_seqs=tuple(s for _, s in kids),  # type: ignore[misc]
        ))
    return families


def _wi_list(seqs: Iterable[int]) -> str:
    """WI numbers ascending — the order the user sees the cards in (the merger's
    own report order stays on :class:`Family` for renders that need it)."""
    return _SEP.join(f"WI-{s}" for s in sorted(seqs))


def files_part(file_seqs: Iterable[int] = ()) -> str:
    """«استند إلى الملف WI-1.» / «استند إلى الملفات WI-1، WI-2.» — ``""`` for none."""
    seqs = sorted({s for s in map(_as_int, file_seqs or ()) if s is not None and s > 0})
    if not seqs:
        return ""
    noun = "الملف" if len(seqs) == 1 else "الملفات"
    return f"استند إلى {noun} {_wi_list(seqs)}."


def _line(body: str, file_seqs: Iterable[int] = ()) -> str:
    """One ``〔[نظام] …〕`` line: ``body``, then the file part; ``""`` when both are empty."""
    text = " ".join(p for p in (body, files_part(file_seqs)) if p)
    return f"〔[نظام] {text}〕" if text else ""


def merged_line(family: Family, file_seqs: Iterable[int] = ()) -> str:
    return _line(
        f"«بحث شامل»: جواب واحد يدمج التقارير {_wi_list(family.child_seqs)} — هي مصادره.",
        file_seqs,
    )


def child_line(family: Family, child_id: str, file_seqs: Iterable[int] = ()) -> str:
    others = [s for c, s in zip(family.child_ids, family.child_seqs) if c != child_id]
    with_others = f"مع {_wi_list(others)} " if others else ""
    return _line(
        f"تقرير من «بحث شامل»: دُمج {with_others}في الجواب المدمج WI-{family.merged_seq}.",
        file_seqs,
    )


def file_line(file_seqs: Iterable[int]) -> str:
    """The line of a report outside any family that cited files; ``""`` for none."""
    return _line("", file_seqs)


def family_lines(
    rows: Iterable[Mapping[str, Any]],
    cited: Mapping[str, Iterable[int]] | None = None,
) -> dict[str, str]:
    """``{item_id: line}`` for every member of every family in ``rows``, and for
    every report in ``cited`` (:func:`load_cited_files`) that cited a live file.

    A member's line ends with its file part; any other cited report gets
    :func:`file_line`. ``cited=None`` (or ``{}``) = the family lines alone.
    A report that two merged items list (not produced today) keeps the line of
    the newest merged item in ``rows`` order — the caller's order wins.
    """
    files = {str(k): tuple(v) for k, v in (cited or {}).items() if k and v}
    lines: dict[str, str] = {}
    for fam in families_from_rows(rows):
        lines[fam.merged_id] = merged_line(fam, files.get(fam.merged_id, ()))
        for cid in fam.child_ids:
            lines.setdefault(cid, child_line(fam, cid, files.get(cid, ())))
    for report_id, seqs in files.items():
        if report_id not in lines:
            line = file_line(seqs)
            if line:
                lines[report_id] = line
    return lines


def with_family_line(text: str | None, line: str | None) -> str:
    """``line`` first, then ``text`` — so a cut summary still starts with it."""
    body = str(text or "")
    if not line:
        return body
    return f"{line}\n{body}" if body.strip() else line


#: How a line opens when it stands for the files alone (singular and plural).
FILES_OPENING = "〔[نظام] استند إلى الملف"

#: How the three lines open — what :func:`strip_family_line` recognises.
LINE_OPENINGS = ("〔[نظام] «بحث شامل»:", "〔[نظام] تقرير من «بحث شامل»:", FILES_OPENING)


def strip_family_line(text: str | None) -> str:
    """Undo :func:`with_family_line` — for a reader that knows no ``WI-n`` (the
    searches' «الخلاصة:» lessons). Text that does not open with a line is returned as is."""
    body = str(text or "")
    if not body.startswith(LINE_OPENINGS):
        return body
    end = body.find("〕")
    if end < 0:
        return body
    return body[end + 1:].lstrip("\n")


def load_family_rows(
    supabase: Any, *, user_id: str, conversation_id: str,
) -> list[dict]:
    """The conversation's live reports, :data:`FAMILY_COLUMNS` only. ``[]`` on any error."""
    if not (supabase and user_id and conversation_id):
        return []
    try:
        resp = (
            supabase.table("workspace_items")
            .select(FAMILY_COLUMNS)
            .eq("user_id", user_id)
            .eq("conversation_id", conversation_id)
            .eq("kind", "agent_search")
            .is_("deleted_at", "null")
            .order("created_at", desc=True)
            .execute()
        )
    except Exception as exc:  # noqa: BLE001 — a relation line is never worth a failed turn
        logger.warning("merge_family: load failed for conversation %s: %s", conversation_id, exc)
        return []
    data = getattr(resp, "data", None) or []
    return [r for r in data if isinstance(r, dict)]


#: The cited file of each ``workspace_item_file_refs`` row (migration 235), through
#: its foreign key BY NAME — the table has two to ``workspace_items`` (``wi_id``, the
#: report; ``item_id``, the file) and PostgREST cannot tell them apart by column
#: (PGRST201, checked live 2026-11-28). ``!inner`` + the filters on ``file.*`` in
#: :func:`load_cited_files` drop a row whose file is deleted, another user's or
#: another conversation's. Pointer columns only — never the file's content.
CITED_FILE_COLUMNS = (
    "wi_id, file:workspace_items!workspace_item_file_refs_item_id_fkey!inner("
    "wi_seq, user_id, conversation_id, deleted_at)"
)

#: Report ids per request (``in_`` travels in the URL; as ``shared.files.store.ID_BATCH``).
_ID_BATCH = 100


def load_cited_files(
    supabase: Any, report_ids: Iterable[str], *, user_id: str, conversation_id: str,
) -> dict[str, tuple[int, ...]]:
    """``{report item_id: WI numbers of the files it cited, ascending}``.

    One read of ``workspace_item_file_refs`` for the reports a listing shows
    (``report_ids`` — scoped by the caller's own user + conversation read), each
    row joined to its cited file, which must be a live item of ``user_id``'s
    ``conversation_id`` — filtered in the query (service-role client: the filters
    are the boundary) and checked again here. The WI number is the file's live
    ``wi_seq``, never the one the row stored. A report with no such file is not
    in the result. ``{}`` with nothing to read or on any error — never raises.
    """
    ids = list(dict.fromkeys(str(i) for i in report_ids or () if i))
    if not (supabase and ids and user_id and conversation_id):
        return {}
    wanted = set(ids)
    found: dict[str, set[int]] = {}
    try:
        for i in range(0, len(ids), _ID_BATCH):
            resp = (
                supabase.table(FILE_REFS_TABLE)
                .select(CITED_FILE_COLUMNS)
                .in_("wi_id", ids[i:i + _ID_BATCH])
                .eq("file.user_id", str(user_id))
                .eq("file.conversation_id", str(conversation_id))
                .is_("file.deleted_at", "null")
                .execute()
            )
            for row in getattr(resp, "data", None) or []:
                if not isinstance(row, Mapping):
                    continue
                report_id = str(row.get("wi_id") or "")
                files = row.get("file")
                for f in files if isinstance(files, list) else [files]:
                    if (
                        report_id in wanted and isinstance(f, Mapping)
                        and str(f.get("user_id") or "") == str(user_id)
                        and str(f.get("conversation_id") or "") == str(conversation_id)
                        and f.get("deleted_at") is None
                        and (_seq(f) or 0) > 0
                    ):
                        found.setdefault(report_id, set()).add(_seq(f))  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001 — a file part is never worth a failed turn
        logger.warning(
            "merge_family: cited files not read for conversation %s (%s)",
            conversation_id, type(exc).__name__,
        )
        return {}
    return {rid: tuple(sorted(seqs)) for rid, seqs in found.items()}


def load_family_lines(
    supabase: Any, *, user_id: str, conversation_id: str, report_ids: Iterable[str] = (),
) -> dict[str, str]:
    """:func:`family_lines` over :func:`load_family_rows`, with the files cited by
    ``report_ids`` — the reports the caller shows — when it names any (one more
    read). ``{}`` on any error."""
    ids = [str(i) for i in report_ids or () if i]
    cited = load_cited_files(
        supabase, ids, user_id=user_id, conversation_id=conversation_id,
    ) if ids else {}
    return family_lines(load_family_rows(
        supabase, user_id=user_id, conversation_id=conversation_id,
    ), cited)


def _is_report(row: Mapping[str, Any]) -> bool:
    # A listing that reads reports only may not select ``kind``.
    return (row.get("kind") or "agent_search") == "agent_search"


def listing_lines(
    supabase: Any,
    rows: Iterable[Mapping[str, Any]],
    *,
    user_id: str,
    conversation_id: str,
    complete: bool = False,
) -> dict[str, str]:
    """:func:`family_lines` of a listing's own ``rows``, with the files its reports cited.

    At most ONE read (:func:`load_cited_files`), and only when ``rows`` hold a
    report. ``complete=True`` says ``rows`` are every live item of the
    conversation: then a conversation with no live numbered item besides its
    reports (and its ``convo_context``) — nothing a report could cite — costs no
    read either. Never raises: ``{}`` on any error.
    """
    try:
        rows = [r for r in rows or () if isinstance(r, Mapping)]
        ids = [str(r["item_id"]) for r in rows if r.get("item_id") and _is_report(r)]
        citable = not complete or any(
            not _is_report(r) and r.get("kind") != "convo_context" and _seq(r) is not None
            for r in rows
        )
        cited = load_cited_files(
            supabase, ids, user_id=user_id, conversation_id=conversation_id,
        ) if ids and citable else {}
        return family_lines(rows, cited)
    except Exception as exc:  # noqa: BLE001
        logger.warning("merge_family: listing lines skipped for conversation %s: %s", conversation_id, exc)
        return {}


__all__ = [
    "CITED_FILE_COLUMNS",
    "FAMILY_COLUMNS",
    "FILES_OPENING",
    "LINE_OPENINGS",
    "MERGED_SUBTYPE",
    "Family",
    "child_line",
    "families_from_rows",
    "family_lines",
    "file_line",
    "files_part",
    "is_merged",
    "listing_lines",
    "load_cited_files",
    "load_family_lines",
    "load_family_rows",
    "merged_line",
    "strip_family_line",
    "with_family_line",
]
