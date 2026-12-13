"""Synthetic fixtures for the «البحث التكميلي» core tests: an in-memory stand-in
for the sync supabase client (the read surface ``load.py`` uses) and builders
for reports, stored URAs, reranker runs and reference rows. No real user text.
"""
from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace
from typing import Any, Callable

from agents.deep_search_v4.ura.schema import (
    CaseURAResult,
    CircularURAResult,
    ComplianceURAResult,
    PrincipleURAResult,
    RegURAResult,
)


class FakeSupabase:
    """Tables are lists of dict rows. ``fail`` — tables whose ``execute()`` raises.
    ``reads`` — ``(table, [(op, column, value), …])`` per executed select."""

    def __init__(self, tables: dict[str, list[dict]] | None = None, fail: set | None = None) -> None:
        self.tables: dict[str, list[dict]] = defaultdict(list)
        for name, rows in (tables or {}).items():
            self.tables[name] = [dict(r) for r in rows]
        self.fail = set(fail or ())
        self.reads: list[tuple[str, list[tuple[str, str, Any]]]] = []

    def table(self, name: str) -> "_Query":
        return _Query(self, name)

    def filters_on(self, table: str) -> list[list[tuple[str, str, Any]]]:
        return [f for t, f in self.reads if t == table]


class _Query:
    def __init__(self, db: FakeSupabase, name: str) -> None:
        self.db, self.name = db, name
        self.preds: list[Callable[[dict], bool]] = []
        self.spec: list[tuple[str, str, Any]] = []
        self.orders: list[tuple[str, bool]] = []

    def select(self, *_a, **_k) -> "_Query":
        return self

    def eq(self, col: str, val: Any) -> "_Query":
        self.spec.append(("eq", col, val))
        self.preds.append(lambda r: str(r.get(col)) == str(val))
        return self

    def in_(self, col: str, vals: list) -> "_Query":
        wanted = {str(v) for v in vals}
        self.spec.append(("in", col, sorted(wanted)))
        self.preds.append(lambda r: str(r.get(col)) in wanted)
        return self

    def is_(self, col: str, val: Any) -> "_Query":
        self.spec.append(("is", col, val))
        self.preds.append(lambda r: r.get(col) is None if val == "null" else True)
        return self

    def order(self, col: str, desc: bool = False) -> "_Query":
        self.orders.append((col, desc))
        return self

    def execute(self) -> SimpleNamespace:
        self.db.reads.append((self.name, list(self.spec)))
        if self.name in self.db.fail:
            raise RuntimeError(f"{self.name} unavailable")
        rows = [dict(r) for r in self.db.tables[self.name] if all(p(r) for p in self.preds)]
        for col, desc in reversed(self.orders):
            rows.sort(key=lambda r: str(r.get(col) or ""), reverse=desc)
        return SimpleNamespace(data=rows)


USER = "11111111-1111-1111-1111-111111111111"
CONVO = "22222222-2222-2222-2222-222222222222"
OTHER_USER = "99999999-9999-9999-9999-999999999999"


def report(
    item_id: str,
    seq: int | None,
    *,
    minute: int,
    content: str = "",
    supplements: list[str] | None = None,
    merged_children: list[str] | None = None,
    user_id: str = USER,
    conversation_id: str = CONVO,
    title: str | None = None,
    injected: list[str] | None = None,
) -> dict:
    """A ``workspace_items`` report row; ``minute`` orders them (larger = newer).
    ``injected`` — the sources a completion carried into it (``metadata.supplement``)."""
    metadata: dict = {"confidence": "medium"}
    if supplements is not None:
        metadata["supplements"] = supplements
    if injected is not None:
        metadata["supplement"] = {"injected": list(injected)}
    if merged_children is not None:
        metadata["subtype"] = "extended_synthesis"
        metadata["children"] = merged_children
    return {
        "item_id": item_id,
        "wi_seq": seq,
        "title": title if title is not None else f"عنوان تجريبي {seq}",
        "kind": "agent_search",
        "created_at": f"2026-12-01T10:{minute:02d}:00+00:00",
        "content_md": content,
        "metadata": metadata,
        "user_id": user_id,
        "conversation_id": conversation_id,
        "deleted_at": None,
    }


def reg(uid: str, rel: str = "medium", sq: list[int] | None = None) -> dict:
    return RegURAResult(
        ref_id=f"reg:{uid}", source_type="chunk", relevance=rel,
        appears_in_sub_queries=list(sq or []), reg_title="نظام تجريبي",
        chunk_content=f"نص مادة تجريبية {uid}",
    ).model_dump()


def case(case_ref: str, rel: str = "medium", sq: list[int] | None = None) -> dict:
    return CaseURAResult(
        ref_id=f"case:{case_ref}", source_type="case", relevance=rel,
        appears_in_sub_queries=list(sq or []), case_content=f"ملخص حكم تجريبي {case_ref}",
        court="محكمة تجريبية",
    ).model_dump()


def principle(uid: str, rel: str = "medium", sq: list[int] | None = None) -> dict:
    return PrincipleURAResult(
        ref_id=f"principle:{uid}", relevance=rel, principle_id=uid,
        appears_in_sub_queries=list(sq or []), text=f"مبدأ تجريبي {uid}",
    ).model_dump()


def service(digest: str, rel: str = "medium", sq: list[int] | None = None) -> dict:
    return ComplianceURAResult(
        ref_id=f"compliance:{digest}", source_type="gov_service", relevance=rel,
        appears_in_sub_queries=list(sq or []), service_name="خدمة تجريبية",
        service_ref=f"SR-{digest}",
    ).model_dump()


def circular(uid: str, rel: str = "medium", sq: list[int] | None = None) -> dict:
    return CircularURAResult(
        ref_id=f"circular:{uid}", source_type="circular", relevance=rel,
        appears_in_sub_queries=list(sq or []), title="تعميم تجريبي", content="نص تعميم تجريبي",
    ).model_dump()


def article40(sq: list[int] | None = None) -> dict:
    return {
        "ref_id": "article:a40", "domain": "articles", "source_type": "article_full",
        "relevance": "medium", "appears_in_sub_queries": list(sq or []),
        "article_id": "a40", "content": "نص مادة مثبتة",
    }


def ura_row(
    item_id: str,
    ura_id: str,
    *,
    sub_queries: list[tuple[int, str, str]],
    high: list[dict] | None = None,
    medium: list[dict] | None = None,
    user_id: str = USER,
    conversation_id: str = CONVO,
) -> dict:
    """A ``retrieval_artifacts`` row. ``sub_queries`` — ``(index, domain, text)``."""
    return {
        "ura_id": ura_id,
        "artifact_id": item_id,
        "user_id": user_id,
        "conversation_id": conversation_id,
        "deleted_at": None,
        "created_at": "2026-12-01T10:00:00+00:00",
        "ura_json": {
            "schema_version": "3.0",
            "sub_queries": [
                {"index": i, "domain": d, "query": t, "rationale": "", "kept_count": 0,
                 # Always TRUE in prod since 11-20 — grading must not read it.
                 "sufficient": True}
                for i, d, t in sub_queries
            ],
            "high_results": list(high or []),
            "medium_results": list(medium or []),
            "dropped": [],
        },
    }


def run(ura_id: str, index: int, kept: list[str], *, family: str = "reg_search",
        text: str = "", sufficient: bool = True) -> dict:
    """A ``reranker_runs`` row; ``kept`` — bare ids."""
    return {
        "ura_id": ura_id,
        "agent_family": family,
        "sub_query_index": index,
        "sub_query_text": text,
        "kept_results": [{"ref_id": k, "relevance": "medium", "source_table": "chunks"} for k in kept],
        "sufficient": sufficient,
    }


def ref(wi_id: str, n: int, ref_id: str, item_id: str | None = None, *, used: bool = True) -> dict:
    """A ``workspace_item_references`` row."""
    tail = ref_id.partition(":")[2]
    return {
        "wi_id": wi_id, "n": n, "ref_id": ref_id,
        "item_id": item_id if item_id is not None else tail,
        "domain": ref_id.partition(":")[0], "used": used,
    }


def db(reports: list[dict], uras: list[dict] = (), runs: list[dict] = (), refs: list[dict] = (),
       fail: set | None = None) -> FakeSupabase:
    return FakeSupabase(
        {
            "workspace_items": list(reports),
            "retrieval_artifacts": list(uras),
            "reranker_runs": list(runs),
            "workspace_item_references": list(refs),
        },
        fail=fail,
    )
