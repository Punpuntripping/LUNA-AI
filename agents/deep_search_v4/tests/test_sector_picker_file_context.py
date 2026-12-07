"""The sector_picker's view of the user's files and its 2–7 bound (owner 2026-12-07).

- the picker gets each forwarded document's heading + summary (never its text) and
  the files' «الخيوط» lines; under «بحث شامل» the summaries only (the search's
  ``planner_brief`` carries its threads);
- with no files the user message is byte-identical to before;
- the prompt tells it to return ``null`` for a file it was told nothing about;
- 7 sectors pass, 8 downgrade to ``None``.

Sync tests (CI has no pytest-asyncio): coroutines run under ``asyncio.run``.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agents.deep_search_v4 import orchestrator as ds_orch
from agents.deep_search_v4.planner import PlannerDeps
from agents.deep_search_v4.planner.apply import build_retrieval_config
from agents.deep_search_v4.planner.models import PlannerDecision
from agents.deep_search_v4.sector_picker import file_context
from agents.deep_search_v4.sector_picker import runner as picker_runner
from agents.deep_search_v4.sector_picker.models import MAX_SECTORS, SectorPickerOutput
from agents.deep_search_v4.sector_picker.prompts import (
    SECTOR_PICKER_SYSTEM_PROMPT,
    build_sector_picker_user_message,
)
from agents.deep_search_v4.shared.context import ContextBlock
from agents.deep_search_v4.shared.sector_vocab.regulations import VALID_SECTORS
from agents.models import WorkspaceItemSnapshot

SUMMARY = "عقد مقاولة لإنشاء مبنى سكني، والنزاع على غرامة التأخير"
FULL_TEXT = "نص العقد الكامل " * 500
THREAD = "- غرامة التأخير — سؤال البحث: هل يجوز تخفيض غرامة التأخير في عقد المقاولة؟"


def _doc(seq: int = 3, doc_type: str = "contract") -> WorkspaceItemSnapshot:
    return WorkspaceItemSnapshot(
        item_id=f"id-{seq}",
        kind="attachment",
        title="عقد المقاولة",
        content_md=FULL_TEXT,
        summary=SUMMARY,
        metadata={"doc_type": doc_type},
        wi_seq=seq,
    )


async def _embed(_text: str):
    return [0.0]


def _spawn(monkeypatch, deps: PlannerDeps) -> tuple[dict, list]:
    """Run ``_spawn_sector_picker_task`` with the picker + thread read faked."""
    captured: dict = {}
    thread_reads: list = []

    async def _picker(**kwargs):
        captured.update(kwargs)
        return ["العقار", "القضاء والمحاكم"]

    async def _threads(supabase, item_ids, *, user_id):
        thread_reads.append((list(item_ids), user_id))
        return [THREAD]

    monkeypatch.setattr(ds_orch, "run_sector_picker", _picker)
    monkeypatch.setattr(ds_orch, "load_file_threads", _threads)
    decision = deps._decision

    async def _main():
        task = ds_orch._spawn_sector_picker_task(
            query="حلّل العقد المرفق وش موقفي",
            decision=decision,
            deps=deps,
            config=build_retrieval_config(decision),
        )
        return await task

    assert asyncio.run(_main()) == ["العقار", "القضاء والمحاكم"]
    return captured, thread_reads


def _deps(items, **kw) -> PlannerDeps:
    decision = PlannerDecision(mode="full", rationale="r")
    return PlannerDeps(
        supabase=object(),  # type: ignore[arg-type]
        embedding_fn=_embed,
        attached_items=list(items),
        user_id="user-1",
        _decision=decision,
        **kw,
    )


# --------------------------------------------------------------------------- wiring


def test_picker_gets_summaries_and_threads_never_the_text(monkeypatch):
    captured, reads = _spawn(monkeypatch, _deps([_doc()]))

    docs = captured["case_documents"]
    assert len(docs) == 1
    assert SUMMARY in docs[0].body
    assert "النص الكامل" not in docs[0].body
    assert FULL_TEXT.strip()[:40] not in docs[0].body
    assert captured["file_threads"] == [THREAD]
    assert reads == [(["id-3"], "user-1")]


def test_no_files_no_read_and_no_documents(monkeypatch):
    captured, reads = _spawn(monkeypatch, _deps([]))
    assert captured["case_documents"] == []
    assert captured["file_threads"] == []
    assert reads == []


def test_a_non_case_document_does_not_reach_the_picker(monkeypatch):
    """The picker sees the documents the expanders see — a reference file is the
    planner's (it reaches the search through ``planner_brief`` only)."""
    captured, reads = _spawn(monkeypatch, _deps([_doc(doc_type="reference")]))
    assert captured["case_documents"] == []
    assert reads == []


def test_extended_search_gets_summaries_but_reads_no_threads(monkeypatch):
    deps = _deps([_doc(doc_type="reference")])
    deps._case_doc_caps = (200_000, 300_000)  # «بحث شامل» whole-file delivery
    captured, reads = _spawn(monkeypatch, deps)
    assert len(captured["case_documents"]) == 1  # no doc_type filter under whole-file
    assert SUMMARY in captured["case_documents"][0].body
    assert captured["file_threads"] == []
    assert reads == []


def test_a_failed_thread_read_still_runs_the_picker(monkeypatch):
    captured: dict = {}

    async def _picker(**kwargs):
        captured.update(kwargs)
        return None

    async def _boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(ds_orch, "run_sector_picker", _picker)
    monkeypatch.setattr(ds_orch, "load_file_threads", _boom)
    deps = _deps([_doc()])

    async def _main():
        return await ds_orch._spawn_sector_picker_task(
            query="q", decision=deps._decision, deps=deps,
            config=build_retrieval_config(deps._decision),
        )

    assert asyncio.run(_main()) is None
    assert captured["file_threads"] == []
    assert len(captured["case_documents"]) == 1


# --------------------------------------------------------------------------- thread lines


def _map(map_id: str, members: list[str], angles: list[dict]) -> dict:
    return {
        "map": {"map_id": map_id},
        "items": [{"item_id": m} for m in members],
        "angles": angles,
    }


def test_read_thread_lines_each_map_once_and_carried_maps(monkeypatch):
    from agents.memory.angle_mapper import library, store

    own = _map("m1", ["a", "b"], [
        {"seq": 1, "title": "غرامة التأخير", "legal_question": "هل تُخفّض؟"},
        {"seq": 2, "title": "  ", "legal_question": "سؤال\nبلا عنوان"},
        {"seq": 3, "title": "", "legal_question": ""},
    ])
    carried = _map("m2", ["elsewhere"], [{"seq": 1, "title": "الضمان", "legal_question": "متى يسقط؟"}])
    own_calls: list = []

    def _own(_sb, item_id):
        own_calls.append(item_id)
        return own if item_id in ("a", "b") else None

    monkeypatch.setattr(store, "load_angle_map_for_item", _own)
    monkeypatch.setattr(library, "load_carried_angle_map", lambda _sb, i: carried if i == "c" else None)

    lines = file_context.read_thread_lines(object(), ["a", "b", "c", "d"])
    assert lines == [
        "- غرامة التأخير — سؤال البحث: هل تُخفّض؟",
        "- سؤال بلا عنوان",
        "- الضمان — سؤال البحث: متى يسقط؟",
    ]
    assert "b" not in own_calls  # already covered by a's map


def test_read_thread_lines_caps_and_never_raises(monkeypatch):
    from agents.memory.angle_mapper import library, store

    many = _map("m1", ["a"], [{"seq": i, "title": f"t{i}", "legal_question": "q"} for i in range(50)])
    monkeypatch.setattr(store, "load_angle_map_for_item", lambda _sb, _i: many)
    monkeypatch.setattr(library, "load_carried_angle_map", lambda _sb, _i: None)
    assert len(file_context.read_thread_lines(object(), ["a"])) == file_context.MAX_THREAD_LINES

    def _boom(*_a):
        raise RuntimeError("db down")

    monkeypatch.setattr(store, "load_angle_map_for_item", _boom)
    assert file_context.read_thread_lines(object(), ["a"]) == []


# --------------------------------------------------------------------------- prompt


def test_message_without_files_is_unchanged():
    blocks = [ContextBlock(label="case_brief", body="ملخص القضية", persistence="case")]
    before = build_sector_picker_user_message("سؤال", "full", "موجز", blocks)
    after = build_sector_picker_user_message(
        "سؤال", "full", "موجز", blocks, case_documents=[], file_threads=[]
    )
    assert after == before
    assert "<attached_files>" not in after and "<file_threads>" not in after


def test_message_with_files_renders_them_before_the_context_blocks():
    doc = ContextBlock(label="case_document", body="### WI-3 · contract\n#### الملخص\n" + SUMMARY, persistence="turn")
    blocks = [ContextBlock(label="case_brief", body="ملخص القضية", persistence="case")]
    msg = build_sector_picker_user_message(
        "سؤال", "full", "موجز", blocks, case_documents=[doc], file_threads=[THREAD, "<b>"]
    )
    assert SUMMARY in msg and THREAD in msg
    assert "&lt;b&gt;" in msg  # escaped
    assert (
        msg.index("<planner_brief>")
        < msg.index("<attached_files>")
        < msg.index("<file_threads>")
        < msg.index("<context_blocks>")
    )


def test_prompt_carries_the_file_rule_and_the_new_bound():
    assert "never guess the subject of a file you have not seen" in SECTOR_PICKER_SYSTEM_PROMPT
    assert "<attached_files>" in SECTOR_PICKER_SYSTEM_PROMPT
    assert "<file_threads>" in SECTOR_PICKER_SYSTEM_PROMPT
    assert "**Maximum:** 7 sectors" in SECTOR_PICKER_SYSTEM_PROMPT
    assert "When in doubt between 8 or more" in SECTOR_PICKER_SYSTEM_PROMPT
    assert "six" not in SECTOR_PICKER_SYSTEM_PROMPT


# --------------------------------------------------------------------------- 2–7 bound


def _run_with_output(monkeypatch, sectors):
    result = SimpleNamespace(
        output=SectorPickerOutput(sectors=sectors, rationale="r"),
        usage=lambda: SimpleNamespace(input_tokens=1, output_tokens=1, details={}),
    )

    class _Agent:
        async def run(self, *_a, **_k):
            return result

    monkeypatch.setattr(picker_runner, "create_sector_picker", lambda **_k: _Agent())
    return asyncio.run(picker_runner.run_sector_picker(query="q", mode="full"))


def test_seven_sectors_pass_eight_do_not(monkeypatch):
    assert MAX_SECTORS == 7
    seven = list(VALID_SECTORS[:7])
    assert _run_with_output(monkeypatch, seven) == seven
    assert _run_with_output(monkeypatch, list(VALID_SECTORS[:8])) is None
