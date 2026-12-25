"""What every agent knows (.claude/plans/shared_context.md): the memory for the four
agents that lacked it, <open_points> for the router and the writer planner, and
nothing at all while the flag is off."""
from __future__ import annotations

import asyncio
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from agents.utils import shared_context as sc
from agents.utils.conversation_memory import MemoryEntry, render_conversation_memory

USER, CONV = "u-1", "c-1"
MEMORY = render_conversation_memory([MemoryEntry(seq=1, kind="fact", content="تاريخ الحكم 2026-05-01")])


@pytest.fixture
def flag(monkeypatch):
    def set_(on: bool, users: str | None = "") -> None:
        monkeypatch.setattr(
            sc, "get_settings", lambda: SimpleNamespace(SHARED_CONTEXT_ENABLED=on, SHARED_CONTEXT_USERS=users),
        )
    return set_


class NoReads:
    """A client that fails the test when anything is read."""

    def table(self, name):  # noqa: ANN001
        raise AssertionError(f"read {name}")


# ── the flag ────────────────────────────────────────────────────────────────


def test_flag(flag):
    flag(False)
    assert not sc.shared_context_enabled(USER)
    flag(True)
    assert sc.shared_context_enabled(USER) and not sc.shared_context_enabled(None)
    flag(True, "someone-else")
    assert not sc.shared_context_enabled(USER)


def test_off_by_default():
    from shared.config import Settings

    assert Settings.model_fields["SHARED_CONTEXT_ENABLED"].default is False


def test_memory_for_follows_the_flag(flag):
    flag(False)
    assert sc.memory_for(USER, MEMORY) is None
    flag(True)
    assert sc.memory_for(USER, MEMORY) == MEMORY
    assert sc.memory_for(USER, None) is None


# ── the memory, agent by agent ──────────────────────────────────────────────


def _analyzer_message(memory: str | None) -> str:
    from agents.memory.artifact_analyzer.context import render_turn_message
    from agents.memory.artifact_analyzer.models import AnalyzerCall

    return render_turn_message(
        AnalyzerCall(question="هل فات موعد الاستئناف؟", user_id=USER, conversation_id=CONV, conversation_memory_md=memory),
        [], [], "<files>F</files>",
    )


def test_analyzer_reads_the_memory():
    plain, full = _analyzer_message(None), _analyzer_message(MEMORY)
    block = f"{MEMORY}\n{sc.ANALYZER_MEMORY_NOTE}\n\n"
    assert "conversation_memory" not in plain
    assert full.replace(block, "") == plain
    assert full.index("</conversation>") < full.index(MEMORY) < full.index("<files>")


def test_completion_search_reads_the_memory():
    from agents.completion_search.prompts import build_user_message

    plain = build_user_message("نظام العمل المادة 77", "deep_planner")
    full = build_user_message("نظام العمل المادة 77", "deep_planner", MEMORY)
    assert full == f"{MEMORY}\n{sc.COMPLETION_MEMORY_NOTE}\n\n{plain}"


def test_completion_tool_passes_the_memory_only_with_the_flag(flag, monkeypatch):
    import agents.completion_search as package
    from agents.completion_search.models import CompletionResult
    from agents.tool_repository.completion_search_tool import register_completion_search

    seen: list = []

    async def fake(request, **kw):
        seen.append(kw["conversation_memory_md"])
        return CompletionResult(request=request, error="stop")

    monkeypatch.setattr(package, "run_completion_search", fake)
    tools: dict = {}
    agent = SimpleNamespace(tool=lambda f: tools.setdefault(f.__name__, f))
    register_completion_search(agent, "deep_planner", library_factory=lambda _d: object())
    ctx = SimpleNamespace(deps=SimpleNamespace(user_id=USER, conversation_memory_md=MEMORY), prompt="")
    for on in (False, True):
        flag(on)
        asyncio.run(tools["complete_search"](ctx, "نظام العمل المادة 77"))
    assert seen == [None, MEMORY]


def _attachment_message(memory: str | None) -> str:
    from agents.attachment_agent.context import Loaded, render_turn_message
    from agents.attachment_agent.models import AttachmentAgentCall

    return render_turn_message(
        AttachmentAgentCall(user_id=USER, conversation_id=CONV, user_message="وين التاريخ؟", conversation_memory_md=memory),
        Loaded(), [],
    )


def test_attachment_agent_reads_the_memory():
    plain, full = _attachment_message(None), _attachment_message(MEMORY)
    assert full.replace(f"{MEMORY}\n{sc.ATTACHMENT_MEMORY_NOTE}\n\n", "") == plain
    assert full.index("</conversation>") < full.index(MEMORY) < full.index("<files>")


def test_attachment_tool_renders_the_routers_entries(flag, monkeypatch):
    from agents.attachment_agent import runner
    from agents.attachment_agent.models import AttachmentAgentResult
    from agents.tool_repository.attachment_agent_tool import ask_attachment_agent_for_deps

    calls: list = []

    async def fake(call, *, supabase):
        calls.append(call.conversation_memory_md)
        return AttachmentAgentResult(outcome="not_found", note="x")

    monkeypatch.setattr(runner, "run_attachment_agent", fake)
    for on in (False, True):
        flag(on)
        asyncio.run(ask_attachment_agent_for_deps(SimpleNamespace(
            supabase=None, user_id=USER, conversation_id=CONV, user_message="وين التاريخ؟",
            wi_alias_map={2: "f-1"},
            workspace_item_summaries=[{"item_id": "f-1", "wi_seq": 2, "kind": "attachment", "title": "عقد"}],
            conversation_memory=[MemoryEntry(seq=1, kind="fact", content="تاريخ الحكم 2026-05-01")],
        ), None))
    assert calls == [None, MEMORY]


def test_compactor_reads_the_memory():
    from agents.memory.convo_compactor.prompts import build_user_message

    messages = [{"role": "user", "content": "مرحبا"}]
    plain = build_user_message(messages, [])
    assert build_user_message(messages, [], conversation_memory_md=MEMORY) == (
        f"{MEMORY}\n{sc.COMPACTOR_MEMORY_NOTE}\n\n{plain}"
    )


def test_memory_block_loader(flag, monkeypatch):
    """Off: no read. On: encoded entry by entry when asked, None on any failure."""
    from agents.utils import conversation_memory as cm

    flag(False)
    assert sc.load_memory_block(NoReads(), CONV, USER) is None

    flag(True)
    monkeypatch.setattr(cm, "load_conversation_memory", lambda *_a: [MemoryEntry(seq=1, kind="fact", content="الهوية 1234567890")])
    assert "1234567890" in sc.load_memory_block(object(), CONV, USER)
    block = sc.load_memory_block(object(), CONV, USER, lambda t: t.replace("1234567890", "1999999999"))
    assert "1999999999" in block and "1234567890" not in block
    assert sc.load_memory_block(NoReads(), None, USER) is None

    def boom(*_a):
        raise RuntimeError("db")

    monkeypatch.setattr(cm, "load_conversation_memory", boom)
    assert sc.load_memory_block(object(), CONV, USER) is None


def test_summaries_read_the_memory():
    from agents.memory.artifact_summarizer.prompts import build_attachment_user_message, build_user_message

    plain = build_attachment_user_message("a.pdf", "نص العقد", "سياق")
    full = build_attachment_user_message("a.pdf", "نص العقد", "سياق", conversation_memory_md=MEMORY)
    assert full == f"{plain}\n\n{MEMORY}\n{sc.FILE_SUMMARY_MEMORY_NOTE}"

    plain = build_user_message("س", "ع", "agent_search", "النص")
    full = build_user_message("س", "ع", "agent_search", "النص", conversation_memory_md=MEMORY)
    assert full.replace(f"{MEMORY}\n{sc.REPORT_SUMMARY_MEMORY_NOTE}\n\n", "") == plain != full


@pytest.mark.parametrize("kind", ["attachment", "agent_search"])
def test_summary_loads_the_conversations_memory(kind, monkeypatch):
    from agents.memory import summarize
    from agents.memory.artifact_summarizer import ArtifactSummaryOutput, AttachmentSummaryOutput

    row = {"item_id": "i", "conversation_id": CONV, "user_id": USER, "kind": kind, "title": "ملف",
           "content_md": "نص " * 200, "metadata": {}}
    asked, got = [], []

    def load(_sb, conversation_id, user_id, encode):
        asked.append((conversation_id, user_id, encode("هوية")))
        return MEMORY

    async def file_run(inp, _deps):
        got.append(inp.conversation_memory_md)
        return AttachmentSummaryOutput(title="ع", summary_md="م")

    async def report_run(inp, _deps):
        got.append(inp.conversation_memory_md)
        return ArtifactSummaryOutput(summary_md="م")

    monkeypatch.setattr(summarize, "load_memory_block", load)
    monkeypatch.setattr(summarize, "run_attachment_summary", file_run)
    monkeypatch.setattr(summarize, "run_artifact_summary", report_run)
    monkeypatch.setattr(summarize, "_summarize_codec", lambda *_a: None)
    monkeypatch.setattr(summarize, "corrections_for_rows", lambda *_a, **_k: {})
    monkeypatch.setattr(summarize, "_load_conversation_context", lambda *_a: "")
    monkeypatch.setattr(summarize, "_mark_attempt", lambda *_a, **_k: {})
    monkeypatch.setattr(summarize, "_persist_summary", lambda *_a, **_k: None)
    monkeypatch.setattr(summarize, "_persist_attachment_summary", lambda *_a, **_k: None)
    monkeypatch.setattr(summarize, "_maybe_scope", lambda *_a: nullcontext())
    monkeypatch.setattr(summarize.files_store, "overlay_files", lambda _sb, rows, **_k: rows)
    query = SimpleNamespace(execute=lambda: SimpleNamespace(data=row))
    for name in ("select", "eq", "maybe_single"):
        setattr(query, name, lambda *_a, **_k: query)
    assert asyncio.run(summarize.summarize_workspace_item(SimpleNamespace(table=lambda _t: query), "i"))
    assert asked == [(CONV, USER, "هوية")] and got == [MEMORY]


def test_threads_read_the_memory_after_the_documents():
    from agents.memory.angle_mapper.prompts import build_user_message

    plain = build_user_message(documents=[], user_words="أنا المقاول", guidance="أعد التحليل")
    full = build_user_message(documents=[], user_words="أنا المقاول", guidance="أعد التحليل", conversation_memory_md=MEMORY)
    block = f"\n{MEMORY}\n{sc.THREADS_MEMORY_NOTE}\n"
    assert full.replace(block, "", 1) == plain != full
    assert full.index("أنا المقاول") < full.index(MEMORY) < full.index("<user_guidance>")


def test_the_file_cutter_gets_no_memory():
    root = Path(__file__).resolve().parents[2] / "agents/memory/attachment_segmenter"
    for source in root.glob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert "conversation_memory" not in text and "shared_context" not in text, source.name


def test_rerankers_get_neither():
    root = Path(__file__).resolve().parents[2] / "agents/deep_search_v4"
    for source in root.rglob("reranker*.py"):
        text = source.read_text(encoding="utf-8")
        assert "conversation_memory_md" not in text and "open_points" not in text, source.name


# ── <open_points> for the router and the writer planner ─────────────────────


def _points():
    from agents.deep_search_v4.supplementary.open_points import OpenPoint

    return [
        OpenPoint(id="T1", kind="thread", title="صحة الشرط الجزائي", score=2, missing="حكم مشابه", closes_with="search"),
        OpenPoint(id="R3", kind="report", title="مدة الاستئناف", score=5, finding="30 يوماً", wi_seq=3),
    ]


def _load(supabase, max_wait_s: float = 5.0) -> str | None:  # noqa: ANN001
    from agents import orchestrator

    return asyncio.run(orchestrator._load_shared_open_points(supabase, USER, CONV, max_wait_s=max_wait_s))


def _block(monkeypatch) -> str | None:
    from agents import orchestrator
    from agents.deep_search_v4.supplementary import open_points

    monkeypatch.setattr(orchestrator, "_load_prior_search_summaries", lambda *_a: ["report"])
    seen = {}

    def load(_sb, *, user_id, conversation_id, prior_searches, encode):
        assert encode is False  # encoded after the timed read
        seen.update(user_id=user_id, conversation_id=conversation_id, prior=prior_searches)
        return _points()

    monkeypatch.setattr(open_points, "load_open_points", load)
    block = _load(object())
    assert not block or seen == {"user_id": USER, "conversation_id": CONV, "prior": ["report"]}
    return block


def test_open_points_loader(flag, monkeypatch):
    from agents import orchestrator
    from agents.deep_search_v4.supplementary.open_points import render_open_points

    flag(False)
    assert _load(NoReads()) is None
    flag(True)
    assert _block(monkeypatch) == render_open_points(_points())

    def boom(*_a):
        raise RuntimeError("db")

    monkeypatch.setattr(orchestrator, "_load_prior_search_summaries", boom)
    assert _load(object()) is None


def test_a_slow_read_never_holds_the_reply_nor_touches_the_codec(flag, monkeypatch):
    from agents import orchestrator
    from agents.deep_search_v4.supplementary import open_points

    flag(True)
    encoded: list = []
    monkeypatch.setattr(orchestrator, "_load_prior_search_summaries", lambda *_a: [])
    monkeypatch.setattr(open_points, "encode_points", lambda *a: encoded.append(a))
    monkeypatch.setattr(open_points, "load_open_points", lambda *_a, **_k: time.sleep(0.4) or _points())
    assert _load(object(), max_wait_s=0.05) is None and not encoded
    assert _load(object()) and len(encoded) == 1


def test_open_points_text_is_encoded(flag, monkeypatch):
    """The points reach the block through the turn codec, like the search planner's."""
    from agents import orchestrator
    from agents.deep_search_v4.supplementary import open_points
    from backend.app.services import masking_service

    flag(True)
    monkeypatch.setattr(orchestrator, "_load_prior_search_summaries", lambda *_a: [])
    monkeypatch.setattr(open_points, "load_open_points", lambda *_a, **_k: [
        open_points.OpenPoint(id="T1", kind="thread", title="هوية 1234567890", missing="صك 1234567890"),
    ])
    monkeypatch.setattr(masking_service, "encode_active", lambda t: (t or "").replace("1234567890", "1999999999"))
    block = _load(object())
    assert block.count("1999999999") == 2 and "1234567890" not in block


def _router_instructions(open_points_md: str | None) -> str:
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from agents.router import router as r

    got: list[str] = []

    def model(messages, info):  # noqa: ANN001
        got.append(messages[-1].instructions or "")
        tool = next(t for t in info.output_tools if "ChatResponse" in t.name)
        return ModelResponse(parts=[ToolCallPart(tool.name, {"message": "تمام"})])

    with r.router_agent.override(model=FunctionModel(model)):
        out = asyncio.run(r.run_router(
            question="وش باقي؟", supabase=None, user_id=USER, conversation_id=CONV, case_id=None,
            case_memory_md=None, case_metadata=None, user_preferences=None, message_history=[],
            open_points_md=open_points_md,
        ))
    assert out.output.message == "تمام"
    return got[0]


def test_router_reads_the_points_last(flag, monkeypatch):
    flag(True)
    block = _block(monkeypatch)
    plain, full = _router_instructions(None), _router_instructions(block)
    assert "<open_points>" not in plain
    # Everything before the section is unchanged, so the cached prefix holds.
    assert full.startswith(plain.rstrip())
    tail = full[len(plain.rstrip()):]
    assert sc.ROUTER_POINTS_NOTE in tail and block in tail
    assert 'score="2"' in tail and "حكم مشابه" in tail


def test_writer_planner_reads_the_points(flag, monkeypatch):
    from agents.writer_planner.lead.tests.kit import Desk, FakeDB, decide

    flag(True)
    block = _block(monkeypatch)
    plain = Desk(monkeypatch, FakeDB(), decide("answer", answer_ar="تمام"))
    plain.run("وش باقي؟")
    full = Desk(monkeypatch, FakeDB(), decide("answer", answer_ar="تمام"))
    full.run("وش باقي؟", open_points_md=block)
    before, after = plain.planner.prompts[0], full.planner.prompts[0]
    section = f"# What the searches settled and what is still open\n\n{sc.WRITER_POINTS_NOTE.rstrip()}\n\n{block}\n\n"
    assert "What the searches settled" not in before
    assert after.replace(section, "") == before


def test_run_writer_loads_the_points(flag, monkeypatch):
    """Both legs go through ``_run_writer``: a fresh turn and a resumed one."""
    from agents import orchestrator
    from agents.writer_planner.lead import runner

    got: list = []

    async def fake(_input, _sb, **kw):
        got.append(kw["open_points_md"])

    monkeypatch.setattr(orchestrator, "writer_lead_on", lambda: True)
    monkeypatch.setattr(runner, "handle_writer_lead_turn", fake)
    flag(True)
    block = _block(monkeypatch)
    turn = SimpleNamespace(user_id=USER, conversation_id=CONV)
    asyncio.run(orchestrator._run_writer(turn, subtype=None, supabase=object()))
    flag(False)
    asyncio.run(orchestrator._run_writer(turn, subtype=None, supabase=NoReads()))
    assert got == [block, None]


# ── which files have a map (one batched read instead of several per file) ────


class Tables:
    """Rows by table; ``in_`` / ``eq`` filter, every query is counted."""

    def __init__(self, **tables):
        self.tables, self.reads = tables, 0

    def table(self, name):  # noqa: ANN001
        return _Query(self, [dict(r) for r in self.tables[name]])


class _Query:
    def __init__(self, db, rows):  # noqa: ANN001
        self.db, self.rows = db, rows

    def select(self, *_a, **_k):
        return self

    def in_(self, key, values):  # noqa: ANN001
        self.rows = [r for r in self.rows if str(r.get(key)) in {str(v) for v in values}]
        return self

    def eq(self, key, value):  # noqa: ANN001
        self.rows = [r for r in self.rows if str(r.get(key)) == str(value)]
        return self

    def execute(self):
        self.db.reads += 1
        return SimpleNamespace(data=self.rows)


def _files_db(**changes) -> Tables:
    items = [
        {"item_id": "own", "file_id": "F1", "user_id": USER, "deleted_at": None},
        {"item_id": "copy", "file_id": "F2", "user_id": USER, "deleted_at": None},
        {"item_id": "elsewhere", "file_id": "F2", "user_id": USER, "deleted_at": None},
        {"item_id": "none", "file_id": "F3", "user_id": USER, "deleted_at": None},
        {"item_id": "gone-copy", "file_id": "F4", "user_id": USER, "deleted_at": None},
        {"item_id": "gone", "file_id": "F4", "user_id": USER, "deleted_at": "2026-12-01"},
    ]
    links = [{"item_id": i, "map_id": f"m-{i}"} for i in ("own", "elsewhere", "gone")]
    return Tables(**{"workspace_items": items, "attachment_angle_map_items": links, **changes})


def test_group_by_map():
    from agents.memory.angle_mapper.library import group_by_map

    db = _files_db()
    db.tables["workspace_items"].append({"item_id": "own2", "file_id": "F5", "user_id": USER, "deleted_at": None})
    db.tables["attachment_angle_map_items"].append({"item_id": "own2", "map_id": "m-own"})
    ids = ["own", "copy", "none", "gone-copy", "own2"]
    # One map's members together, a live copy's file alone; not a file with no map,
    # nor one whose mapped copy was deleted.
    assert group_by_map(db, ids, user_id=USER) == [["own", "own2"], ["copy"]]
    assert db.reads == 3
    assert group_by_map(db, [], user_id=USER) == []
    assert group_by_map(NoReads(), ids, user_id=USER) is None


@pytest.mark.parametrize("groups", [[["c", "d"], ["a"]], None])
def test_maps_keep_their_order_and_come_once(monkeypatch, groups):
    """Side by side or one by one: the same maps, in the order their files came."""
    from agents.memory.angle_mapper import library, store
    from agents.memory.search_assessor.threads import conversation_maps

    def stored(map_id, *items, user=USER):
        return {"map": {"map_id": map_id, "user_id": user}, "items": [{"item_id": i} for i in items]}

    has = {"a": stored("m-a", "a"), "c": stored("m-c", "c", "d"), "d": stored("m-c", "c", "d")}
    got: list[str] = []
    monkeypatch.setattr(library, "group_by_map", lambda *_a, **_k: groups)
    monkeypatch.setattr(store, "load_fresh_angle_map_for_item", lambda _sb, i: got.append(i) or has.get(i))
    monkeypatch.setattr(library, "load_carried_angle_map", lambda *_a: None)
    maps = conversation_maps(object(), ["a", "b", "c", "d"], user_id=USER)
    assert [m["map"]["map_id"] for m in maps] == ["m-a", "m-c"]
    assert sorted(got) == (["a", "c"] if groups else ["a", "b", "c"])  # "d" came with "c"
    assert conversation_maps(object(), ["a", "c"], user_id="other") == []
