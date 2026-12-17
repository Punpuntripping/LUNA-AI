"""The files gate on a CheckPriorReports turn (plan analyzer_attachments.md D1/D2/D3).

``_route`` runs for real with the router, the analyzer, the reply writer and the
dispatch stubbed, over a fake Supabase that applies the scope filters:

* new files over ``NEW_FILE_MAX_CHARS`` (all together), or one without text →
  no analyzer, a deep search with the new files first;
* within the limit → the analyzer, with the new files and the router's picks as
  ``file_item_ids``; an "insufficient" verdict searches with the new files first;
* another user's, a deleted, another conversation's or a non-file item on the
  message is not a new file;
* flag off, or the analyzer off → today's path, no read of the message's files.

Offline; ``asyncio.run`` (CI has no pytest-asyncio).
"""
from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from agents import orchestrator as orch
from agents.memory.artifact_analyzer.models import AnalyzerCall, AnalyzerResult, VerifiedQuote
from agents.models import MAX_ATTACHED_ITEMS, CheckPriorReports, SpecialistResult
from agents.router import router as rr
from agents.utils.prior_coverage import NEW_FILE_MAX_CHARS
from shared.files import flags as files_flags

USER = "11111111-1111-1111-1111-111111111111"
OTHER_USER = "99999999-9999-9999-9999-999999999999"
CONVO = "22222222-2222-2222-2222-222222222222"
OTHER_CONVO = "88888888-8888-8888-8888-888888888888"
MSG = "33333333-3333-3333-3333-333333333333"

REPORT = "rep-0000"      # WI-2, the earlier search
OLD_FILE = "old-file"    # WI-1, a file an earlier search read (the router's pick)
MEMO = "memo-0001"       # a save_memo note (force-attached)
QUESTION = "السؤال من ريحان: هل السند لأمر؟\nالجواب من المستخدم: مرفق"


# --------------------------------------------------------------------------- #
# Fake Supabase
# --------------------------------------------------------------------------- #


class _Query:
    def __init__(self, db: "_DB", table: str) -> None:
        self.db, self.table, self.filters = db, table, []

    def select(self, columns: str) -> "_Query":
        self.db.reads.append((self.table, columns))
        return self

    def eq(self, key: str, value: Any) -> "_Query":
        self.filters.append(lambda r, k=key, v=value: str(r.get(k)) == str(v))
        return self

    def in_(self, key: str, values: list) -> "_Query":
        wanted = {str(v) for v in values}
        self.filters.append(lambda r, k=key: str(r.get(k)) in wanted)
        return self

    def is_(self, key: str, value: str) -> "_Query":
        assert value == "null"
        self.filters.append(lambda r, k=key: r.get(k) is None)
        return self

    def execute(self) -> Any:
        if self.table in self.db.fail:
            raise RuntimeError("database down")
        rows = [dict(r) for r in self.db.rows.get(self.table, []) if all(f(r) for f in self.filters)]
        return SimpleNamespace(data=rows)


class _DB:
    def __init__(self, rows: dict[str, list[dict]] | None = None) -> None:
        self.rows = rows or {}
        self.reads: list[tuple[str, str]] = []
        self.fail: set[str] = set()

    def table(self, name: str) -> _Query:
        return _Query(self, name)

    def read_tables(self) -> list[str]:
        return [t for t, _ in self.reads]


def _item(item_id: str, chars: int | None, **over: Any) -> dict:
    """A live attachment of USER in CONVO with ``chars`` characters of text."""
    return {
        "item_id": item_id, "user_id": USER, "conversation_id": CONVO, "kind": "attachment",
        "content_md": None if chars is None else "ن" * chars, "deleted_at": None, **over,
    }


def _db(*items: dict, on_message: list[str] | None = None) -> _DB:
    """``items`` in workspace_items; ``on_message`` (default: all) on MSG."""
    ids = [i["item_id"] for i in items] if on_message is None else on_message
    return _DB({
        "workspace_items": list(items),
        "message_attachments": [{"message_id": MSG, "document_id": i} for i in ids],
    })


# --------------------------------------------------------------------------- #
# The turn, with everything around the gate stubbed
# --------------------------------------------------------------------------- #


def _decision(**over: Any) -> CheckPriorReports:
    return CheckPriorReports(**{
        "task_label": "سداد الدين", "target_wi": "WI-2", "target_item_id": REPORT,
        "attached_wis": ["WI-1"], "attached_item_ids": [OLD_FILE], **over,
    })


def _verdict(verdict: str) -> AnalyzerResult:
    return AnalyzerResult(
        verdict=verdict, restatement="س", missing=["ن"],
        quotes=[VerifiedQuote(text="ق", source_name="م")],
    )


@pytest.fixture
def env(monkeypatch):
    seen: dict[str, Any] = {
        "dispatch": [], "calls": [], "waits": [], "router": [],
        "decision": _decision(), "memos": [MEMO], "result": _verdict("sufficient"),
        "summaries": [{"item_id": REPORT, "wi_seq": 2, "kind": "agent_search"}],
    }

    async def fake_analyze(call: AnalyzerCall, _supabase: Any) -> AnalyzerResult:
        seen["calls"].append(call)
        return seen["result"]

    async def fake_reply(_result: AnalyzerResult, **_k: Any) -> SpecialistResult:
        return SpecialistResult(chat_summary="الجواب")

    async def fake_links(*_a: Any, **_k: Any) -> list:
        return []

    async def fake_dispatch(**kwargs: Any):
        seen["dispatch"].append(kwargs)
        yield {"type": "token", "text": "بحث"}

    async def fake_wait(_ctx: Any, _task: Any, _convo: str, *, consumer: str = "other") -> None:
        seen["waits"].append(consumer)

    async def fake_router(**kwargs: Any) -> rr.RouterRunResult:
        seen["router"].append(kwargs)
        return rr.RouterRunResult(
            output=seen["decision"], force_attach_item_ids=list(seen["memos"]),
        )

    async def no_lock(*_a: Any, **_k: Any) -> None:
        return None

    def fake_context(*_a: Any, **_k: Any) -> SimpleNamespace:
        return SimpleNamespace(
            case_memory_md=None, case_metadata=None, user_preferences=None,
            user_call_name=None, message_history=[],
            workspace_item_summaries=list(seen["summaries"]),
            compaction_summary_md=None, conversation_memory=[], conversation_memory_md=None,
            pending_handoff=None,
        )

    import agents.memory.artifact_analyzer as analyzer
    import agents.responder.prior_report as reply
    import agents.responder.ruling_links as links

    monkeypatch.setattr(analyzer, "analyze", fake_analyze)
    monkeypatch.setattr(reply, "write_prior_report_reply", fake_reply)
    monkeypatch.setattr(links, "ruling_links", fake_links)
    monkeypatch.setattr(orch, "_dispatch", fake_dispatch)
    monkeypatch.setattr(orch, "_wait_for_memory_writer", fake_wait)
    monkeypatch.setattr(orch, "_load_recent_messages", lambda *_a, **_k: [])
    monkeypatch.setattr(orch, "_router_extended_view", lambda *_a, **_k: None)
    monkeypatch.setattr(orch, "_record_follow_up_status", lambda *_a, **_k: None)
    monkeypatch.setattr(orch, "analyzer_enabled", lambda _u: True)
    monkeypatch.setattr(orch, "files_enabled", lambda _u: True)
    monkeypatch.setattr("agents.router.router.run_router", fake_router)
    monkeypatch.setattr("agents.router.context.load_router_context", fake_context)
    monkeypatch.setattr("shared.workspace.preview_lock.resolve_lock_policy", no_lock)
    monkeypatch.setattr("agents.utils.welcome.resolve_welcome", lambda *_a, **_k: None)
    monkeypatch.setattr("agents.utils.welcome.mark_welcomed", lambda *_a, **_k: None)
    monkeypatch.setattr("agents.utils.search_first.is_search_newcomer", lambda *_a, **_k: False)
    monkeypatch.setattr(
        "agents.utils.attachment_agent_flags.attachment_agent_enabled", lambda *_a, **_k: False
    )
    monkeypatch.setattr(
        "backend.app.services.masking_service.persist_new_mappings", lambda *_a, **_k: None
    )
    # Files read from workspace_items, as with the user_files switch off.
    with files_flags.override(read=False):
        yield seen


def _route(db: _DB) -> list[dict]:
    async def _go() -> list[dict]:
        return [ev async for ev in orch._route(
            question=QUESTION, supabase=db, user_id=USER, conversation_id=CONVO,
            case_id=None, user_message_id=MSG, assistant_message_id="am-1",
        )]

    return asyncio.run(_go())


def _searched(env: dict) -> dict:
    assert env["calls"] == [], "the analyzer must not run"
    assert len(env["dispatch"]) == 1
    sent = env["dispatch"][0]
    assert sent["agent_family"] == "deep_search"
    return sent


# --------------------------------------------------------------------------- #
# D1 — over the limit: a new deep search with the files
# --------------------------------------------------------------------------- #


def test_a_big_new_file_searches_with_the_files_first(env):
    events = _route(_db(_item("big", 1_154)))
    sent = _searched(env)
    assert sent["attached_item_ids"] == ["big", OLD_FILE, MEMO]
    assert sent["task_label"] == "سداد الدين"
    assert sent["target_item_id"] == REPORT
    assert sent["describe_query"] == QUESTION
    # No analyzer behind it: the planner may not send the turn back to one.
    assert sent["analyzer_checked"] is True
    assert sent["analyzer_handoff"] is None
    # The memory writer is waited for the way any deep-search dispatch waits.
    assert env["waits"] == [orch._memory_consumer("deep_search")]
    assert {"type": "agent_selected", "agent_family": "deep_search"} in events


def test_the_limit_counts_all_the_files_together(env):
    _route(_db(_item("a", 600), _item("b", 600)))
    assert _searched(env)["attached_item_ids"] == ["a", "b", OLD_FILE, MEMO]


@pytest.mark.parametrize("chars", [None, 0])
def test_a_file_without_text_counts_as_over(env, chars):
    _route(_db(_item("small-but-unread", chars), _item("tiny", 20)))
    assert _searched(env)["attached_item_ids"] == ["small-but-unread", "tiny", OLD_FILE, MEMO]


def test_whitespace_is_no_text(env):
    _route(_db(_item("blank", 5, content_md="  \n ")))
    assert _searched(env)["attached_item_ids"][0] == "blank"


def test_a_failed_read_searches_with_the_messages_ids(env):
    db = _db(_item("small", 100))
    db.fail.add("workspace_items")
    _route(db)
    assert _searched(env)["attached_item_ids"] == ["small", OLD_FILE, MEMO]


def test_a_new_file_the_router_also_picked_is_listed_once(env):
    env["decision"] = _decision(attached_wis=["WI-7", "WI-1"], attached_item_ids=["big", OLD_FILE])
    _route(_db(_item("big", 5_000)))
    assert _searched(env)["attached_item_ids"] == ["big", OLD_FILE, MEMO]


@pytest.mark.parametrize(("chars", "searched"), [(NEW_FILE_MAX_CHARS, False), (NEW_FILE_MAX_CHARS + 1, True)])
def test_the_limit_itself_still_goes_to_the_analyzer(env, chars, searched):
    _route(_db(_item("f", chars)))
    assert bool(env["dispatch"]) is searched
    assert bool(env["calls"]) is not searched


# --------------------------------------------------------------------------- #
# D2 — within the limit: the analyzer reads them
# --------------------------------------------------------------------------- #


def test_a_small_new_file_goes_to_the_analyzer_with_the_files(env):
    events = _route(_db(_item("small", 400)))
    assert env["dispatch"] == []
    (call,) = env["calls"]
    assert tuple(call.file_item_ids) == ("small", OLD_FILE)
    # Only the file that came with this message is marked new.
    assert tuple(call.new_file_item_ids) == ("small",)
    # The report picks are today's: the router's picks and the memo.
    assert list(call.picked_item_ids) == [OLD_FILE, MEMO]
    assert call.pointed_item_id == REPORT
    assert env["waits"] == ["analyzer"]
    assert {"type": "token", "text": "الجواب"} in events


def test_insufficient_searches_with_the_new_files_first(env):
    env["result"] = _verdict("insufficient")
    _route(_db(_item("small", 400)))
    (sent,) = env["dispatch"]
    assert sent["attached_item_ids"] == ["small", OLD_FILE, MEMO]
    assert sent["analyzer_checked"] is True
    assert sent["analyzer_handoff"]["missing"] == ["ن"]


def test_no_new_files_still_hands_the_router_picks_as_files(env):
    env["result"] = _verdict("insufficient")
    _route(_db())
    (call,) = env["calls"]
    assert tuple(call.file_item_ids) == (OLD_FILE,)
    assert tuple(call.new_file_item_ids) == ()
    # Today's search list when nothing new came with the message.
    assert env["dispatch"][0]["attached_item_ids"] == [OLD_FILE, MEMO]


def test_only_the_users_live_files_in_this_conversation_count(env):
    db = _db(
        _item("stranger", 9_000, user_id=OTHER_USER),
        _item("deleted", 9_000, deleted_at="2026-12-01"),
        _item("elsewhere", 9_000, conversation_id=OTHER_CONVO),
        _item("library-page", 9_000, kind="references"),
        _item("blog-post", 9_000, kind="agent_search"),
        _item("small", 300),
    )
    _route(db)
    assert env["dispatch"] == []
    (call,) = env["calls"]
    assert tuple(call.file_item_ids) == ("small", OLD_FILE)
    assert tuple(call.new_file_item_ids) == ("small",)


def test_an_item_not_on_this_message_is_not_new(env):
    _route(_db(_item("earlier-big", 9_000), _item("small", 50), on_message=["small"]))
    assert env["dispatch"] == []
    assert tuple(env["calls"][0].file_item_ids) == ("small", OLD_FILE)
    assert tuple(env["calls"][0].new_file_item_ids) == ("small",)


# --------------------------------------------------------------------------- #
# Flag off / analyzer off — today's paths
# --------------------------------------------------------------------------- #


def test_flag_off_is_todays_analyzer_call(env, monkeypatch):
    monkeypatch.setattr(orch, "files_enabled", lambda _u: False)
    db = _db(_item("big", 9_000))
    _route(db)
    assert env["dispatch"] == []
    (call,) = env["calls"]
    assert call == AnalyzerCall(
        question=QUESTION, user_id=USER, conversation_id=CONVO, case_id=None,
        recent_messages=[], picked_item_ids=[OLD_FILE, MEMO], pointed_item_id=REPORT,
        after_revert=False,
    )
    assert "message_attachments" not in db.read_tables()
    assert env["router"][0]["analyzer_files_on"] is False


def test_analyzer_off_is_todays_dispatch(env, monkeypatch):
    monkeypatch.setattr(orch, "analyzer_enabled", lambda _u: False)
    db = _db(_item("big", 9_000))
    _route(db)
    sent = _searched(env)
    assert sent["attached_item_ids"] == [OLD_FILE, MEMO]
    assert sent["analyzer_checked"] is False
    assert "message_attachments" not in db.read_tables()
    assert env["router"][0]["analyzer_files_on"] is False


def test_no_prior_report_is_todays_dispatch(env):
    env["summaries"] = [{"item_id": "n1", "wi_seq": 4, "kind": "note"}]
    db = _db(_item("big", 9_000))
    _route(db)
    sent = _searched(env)
    assert sent["attached_item_ids"] == [OLD_FILE, MEMO]
    assert sent["analyzer_checked"] is False
    assert "message_attachments" not in db.read_tables()


@pytest.mark.parametrize(
    ("analyzer", "files", "expected"),
    [(True, True, True), (True, False, False), (False, True, False), (False, False, False)],
)
def test_the_router_is_told_only_when_the_check_reads_files(env, monkeypatch, analyzer, files, expected):
    monkeypatch.setattr(orch, "analyzer_enabled", lambda _u: analyzer)
    monkeypatch.setattr(orch, "files_enabled", lambda _u: files)
    _route(_db())
    assert env["router"][0]["analyzer_files_on"] is expected


def test_the_gate_logs_its_counts(env, caplog):
    with caplog.at_level(logging.INFO, logger=orch.logger.name):
        _route(_db(_item("a", 700), _item("b", 454)))
    line = next(r.getMessage() for r in caplog.records if "analyzer files gate" in r.getMessage())
    assert "files_n=2" in line and "chars=1154" in line and "decision=deep_search" in line


# --------------------------------------------------------------------------- #
# _run_prior_check on its own (the planner's revert reaches it without _route)
# --------------------------------------------------------------------------- #


def _prior_check(**over: Any) -> None:
    async def _go() -> None:
        async for _ev in orch._run_prior_check(**{
            "question": "س", "supabase": None, "user_id": USER, "conversation_id": CONVO,
            "case_id": None, "user_message_id": MSG, "assistant_message_id": "am-1",
            "task_label": "ت", "target_item_id": None, "attached_item_ids": [OLD_FILE, REPORT],
            **over,
        }):
            pass

    asyncio.run(_go())


def test_without_file_ids_the_picks_are_the_files(env):
    _prior_check(after_revert=True)
    assert tuple(env["calls"][0].file_item_ids) == (OLD_FILE, REPORT)


def test_without_file_ids_the_picks_are_the_files_and_none_is_new(env):
    _prior_check(after_revert=True)
    assert tuple(env["calls"][0].new_file_item_ids) == ()


def test_flag_off_the_analyzer_gets_no_files(env, monkeypatch):
    monkeypatch.setattr(orch, "files_enabled", lambda _u: False)
    _prior_check(file_item_ids=["small"], new_file_item_ids=["small"])
    assert tuple(env["calls"][0].file_item_ids) == ()
    assert tuple(env["calls"][0].new_file_item_ids) == ()


# --------------------------------------------------------------------------- #
# _files_first — the cap
# --------------------------------------------------------------------------- #


def test_files_first_order_and_dedupe():
    assert orch._files_first(["n1", "n2"], ["p1", "n1", "p1"], ["m1", "n2"]) == ["n1", "n2", "p1", "m1"]


def test_files_first_never_drops_a_new_file_for_an_older_pick():
    new = [f"n{i}" for i in range(15)]
    picks = [f"p{i}" for i in range(MAX_ATTACHED_ITEMS)]
    out = orch._files_first(new, picks, ["m1"])
    assert len(out) == MAX_ATTACHED_ITEMS
    assert out[:15] == new and out[-1] == "m1"
    assert out[15:-1] == picks[: MAX_ATTACHED_ITEMS - 16]


def test_files_first_keeps_every_new_file_past_the_cap():
    new = [f"n{i}" for i in range(MAX_ATTACHED_ITEMS + 2)]
    assert orch._files_first(new, ["p1"]) == new
