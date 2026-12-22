"""In-memory PostgREST stand-in for the writer-lead tests: any table, the query
shapes the feature uses, and migration 257's numbering.

``migrated=False`` answers like the database before migration 257: any read or
write of a new column or table raises, so a flag-off test proves nothing asks for
them. All data in the tests that use it is invented.
"""
from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from shared.files.tests.user_files_fake import _path, split_columns

NEW_COLUMNS = {
    "workspace_items": {"draft_thread_id", "draft_no", "based_on_item_id", "change_label"},
    "conversation_questions": {"asked_by", "multi", "request_id"},
}
NEW_TABLES = {"writer_sessions"}
PRIMARY = {
    "workspace_items": "item_id", "conversation_questions": "question_id",
    "messages": "message_id", "writer_sessions": "conversation_id",
}


class Result:
    def __init__(self, data: Any) -> None:
        self.data = data
        self.count = len(data) if isinstance(data, list) else None


class Query:
    def __init__(self, db: "FakeDB", name: str) -> None:
        self.db, self.name = db, name
        self.op, self.cols, self.payload = "select", None, None
        self.filters: list = []
        self.orders: list = []
        self.n: int | None = None
        self.single = False
        self.conflict: str | None = None

    def select(self, cols: str = "*", **_k) -> "Query":
        self.cols = cols
        self.db.selects.append((self.name, cols))
        return self

    def _write(self, op: str, payload: Any) -> "Query":
        self.op, self.payload = op, copy.deepcopy(payload)
        return self

    def insert(self, payload):
        return self._write("insert", payload)

    def update(self, payload):
        return self._write("update", payload)

    def upsert(self, payload, on_conflict: str | None = None, **_k):
        self.conflict = on_conflict
        return self._write("upsert", payload)

    def delete(self):
        return self._write("delete", None)

    def _f(self, col, test) -> "Query":
        self.filters.append((col, test))
        return self

    def eq(self, col, val):
        return self._f(col, lambda a: a is not None and str(a) == str(val))

    def neq(self, col, val):
        return self._f(col, lambda a: a is not None and str(a) != str(val))

    def in_(self, col, vals):
        wanted = {str(v) for v in vals}
        return self._f(col, lambda a: a is not None and str(a) in wanted)

    def is_(self, col, _val):
        return self._f(col, lambda a: a is None)

    def gt(self, col, val):
        return self._f(col, lambda a: a is not None and str(a) > str(val))

    def gte(self, col, val):
        return self._f(col, lambda a: a is not None and str(a) >= str(val))

    def lt(self, col, val):
        return self._f(col, lambda a: a is not None and str(a) < str(val))

    def order(self, col, desc: bool = False, **_k):
        self.orders.append((col, desc))
        return self

    def limit(self, n):
        self.n = n
        return self

    def maybe_single(self):
        self.single = True
        return self

    def _check_schema(self) -> None:
        if self.db.migrated:
            return
        new = NEW_COLUMNS.get(self.name, set())
        asked = set(re.findall(r"\w+", self.cols or "")) | {c for c, _ in self.filters}
        for row in self.payload if isinstance(self.payload, list) else [self.payload or {}]:
            asked |= set(row)
        if self.name in NEW_TABLES or asked & new:
            raise RuntimeError(f"42703: {self.name} {sorted(asked & new)} does not exist (257 not applied)")

    def execute(self) -> Result:
        self._check_schema()
        if self.name in self.db.fail_tables:
            raise RuntimeError(f"{self.name} unavailable")
        rows = self.db.tables.setdefault(self.name, [])
        if self.op == "insert":
            many = self.payload if isinstance(self.payload, list) else [self.payload]
            return Result([copy.deepcopy(self.db.insert(self.name, r)) for r in many])
        if self.op == "upsert":
            many = self.payload if isinstance(self.payload, list) else [self.payload]
            key = self.conflict or PRIMARY.get(self.name, "id")
            out = []
            for r in many:
                hit = next((x for x in rows if str(x.get(key)) == str(r.get(key))), None)
                if hit is None:
                    out.append(copy.deepcopy(self.db.insert(self.name, r)))
                else:
                    hit.update(copy.deepcopy(r))
                    out.append(copy.deepcopy(hit))
            return Result(out)
        found = [r for r in rows if all(t(_path(r, c)) for c, t in self.filters)]
        if self.op == "update":
            for r in found:
                r.update(copy.deepcopy(self.payload))
            self.db.updates.append((self.name, [r.get(PRIMARY.get(self.name, "id")) for r in found], self.payload))
            return Result(copy.deepcopy(found))
        if self.op == "delete":
            self.db.tables[self.name] = [r for r in rows if r not in found]
            return Result(copy.deepcopy(found))
        for col, desc in reversed(self.orders):
            found.sort(key=lambda r: (_path(r, col) is not None, _sortable(_path(r, col))), reverse=desc)
        found = found[: self.n] if self.n is not None else found
        data = [self._project(r) for r in found]
        return Result((data[0] if data else None) if self.single else data)

    def _project(self, row: dict) -> dict:
        if not self.cols or self.cols.strip() == "*":
            return copy.deepcopy(row)
        out = {}
        for col in split_columns(self.cols):
            m = re.fullmatch(r"(\w+):(.+)", col)
            alias, expr = (m.group(1), m.group(2).strip()) if m else (None, col)
            out[alias or re.split(r"->>|->", expr)[-1]] = copy.deepcopy(_path(row, expr))
        return out


def _sortable(v: Any) -> Any:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v or "")


class FakeDB:
    def __init__(self, *, migrated: bool = True, **tables: list[dict]) -> None:
        self.migrated = migrated
        self.tables: dict[str, list[dict]] = {}
        self.selects: list[tuple[str, str]] = []
        self.updates: list[tuple] = []
        self.fail_tables: set[str] = set()
        self._clock = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)
        for name, rows in tables.items():
            for r in rows:
                self.insert(name, r)

    def table(self, name: str) -> Query:
        return Query(self, name)

    def rpc(self, name: str, _params: dict):
        raise RuntimeError(f"PGRST202: {name} not in this fake")

    def rows(self, name: str) -> list[dict]:
        return self.tables.get(name, [])

    def item(self, item_id: str) -> dict:
        return next(r for r in self.rows("workspace_items") if r["item_id"] == item_id)

    def drafts(self) -> list[dict]:
        return [r for r in self.rows("workspace_items") if r["kind"] == "agent_writing" and not r.get("deleted_at")]

    def insert(self, name: str, row: dict) -> dict:
        row = copy.deepcopy(row)
        rows = self.tables.setdefault(name, [])
        self._clock += timedelta(seconds=1)
        row.setdefault("created_at", self._clock.isoformat())
        row.setdefault("updated_at", row["created_at"])
        key = PRIMARY.get(name)
        if key:
            row.setdefault(key, str(uuid.uuid4()))
        if name == "workspace_items":
            row.setdefault("deleted_at", None)
            row.setdefault("metadata", {})
            row.setdefault("word_count", len(str(row.get("content_md") or "").split()))
            same = [r for r in rows if r.get("conversation_id") == row.get("conversation_id")]
            if row.get("wi_seq") is None:
                row["wi_seq"] = max([r.get("wi_seq") or 0 for r in same], default=0) + 1
            if self.migrated and row.get("kind") == "agent_writing":   # assign_workspace_item_draft
                thread = row.get("draft_thread_id")
                if not thread or thread == row["item_id"]:
                    row["draft_thread_id"], row["draft_no"] = row["item_id"], 1
                else:
                    mates = [r for r in same if r.get("draft_thread_id") == thread and r["user_id"] == row["user_id"]]
                    if not mates:
                        raise RuntimeError("workspace_items_draft_thread_unknown")
                    row["draft_no"] = max(r["draft_no"] for r in mates) + 1
        if name == "conversation_questions":
            row.setdefault("status", "open")
            row.setdefault("answer", None)
            if self.migrated:
                row.setdefault("asked_by", "search")
                row.setdefault("multi", False)
                row.setdefault("request_id", None)
        rows.append(row)
        return row
