"""The editor's summary mode (editor_summarize.md): a shorter NEW copy, the
original never written, lengths counted in code.

FunctionModel scripts the LLM. The runner's own fetch goes through a tiny
in-file fake; the insert and the reference copy are monkeypatched.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.messages import (
    ModelResponse,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

import agents.artifact_editor.summarize as sm
from agents.artifact_editor.length import measure

OWNER = "user-A"
CONVO = "conv-A"
SOURCE_ID = "wi-src"

ORIGINAL = (
    "# مذكرة جوابية\n\n"
    "## بيانات القضية\nالمحكمة العامة بمكة، الدعوى رقم 4870553998.\n\n"
    "## الدفوع الشكلية: سابقة الأوان\n" + ("نتمسك بعدم قبول الدعوى لسابقة أوانها. " * 30) + "\n\n"
    "## انتفاء الصورية\n" + ("العلاقة تبادلية مشروطة بشرطين. " * 30) + "\n\n"
    "## الطلبات\n1. عدم قبول الدعوى.\n"
)
SHORT = (
    "## الدفوع الشكلية: سابقة الأوان\nنتمسك بعدم قبول الدعوى لسابقة أوانها.\n\n"
    "## انتفاء الصورية\nالعلاقة تبادلية مشروطة بشرطين."
)
SHORTER = SHORT.replace("مشروطة بشرطين", "مشروطة")

ROW = {
    "item_id": SOURCE_ID,
    "user_id": OWNER,
    "conversation_id": CONVO,
    "kind": "agent_writing",
    "title": "مذكرة جوابية في الدعوى",
    "content_md": ORIGINAL,
    "case_id": None,
    "agent_family": "writing",
    "metadata": {"subtype": "defense_brief", "revised_from": "old", "exhibits": [1]},
    "describe_query": "مذكرة",
    "deleted_at": None,
}


class _Query:
    def __init__(self, rows: list[dict], log: list) -> None:
        self._rows = rows
        self._filters: list[Any] = []
        self._log = log

    def select(self, _cols):
        return self

    def eq(self, col, val):
        self._filters.append(lambda r: r.get(col) == val)
        return self

    def is_(self, col, _val):
        self._filters.append(lambda r: r.get(col) is None)
        return self

    def maybe_single(self):
        return self

    def update(self, payload):  # the source must never be written
        self._log.append(("update", payload))
        return self

    def execute(self):
        rows = [r for r in self._rows if all(f(r) for f in self._filters)]
        return SimpleNamespace(data=rows[0] if rows else None)


def _supabase(row: dict | None = ROW):
    log: list = []
    rows = [dict(row)] if row else []
    return SimpleNamespace(table=lambda _n: _Query(rows, log), log=log)


@pytest.fixture
def saved(monkeypatch):
    inserts: list[dict] = []
    ref_copies: list[tuple] = []

    def fake_insert(_supabase, **kw):
        inserts.append(kw)
        return {"item_id": "wi-new", "wi_seq": 9, "title": sm.copy_title(kw["source"]["title"])}

    def fake_refs(_supabase, source_id, new_id):
        ref_copies.append((source_id, new_id))
        return 0

    monkeypatch.setattr(sm, "_insert_copy", fake_insert)
    monkeypatch.setattr(sm, "_copy_references", fake_refs)
    return SimpleNamespace(inserts=inserts, refs=ref_copies)


def _script(*steps):
    """FunctionModel that plays ``steps`` in order; each is (tool, args) or
    ("final", result_args). Records every tool return it sees."""
    seen: list[str] = []
    calls = iter(steps)

    def model_fn(messages, info: AgentInfo):
        for part in messages[-1].parts:
            if isinstance(part, (ToolReturnPart, RetryPromptPart)):
                seen.append(str(part.content))
        name, args = next(calls)
        if name == "final":
            name = info.output_tools[0].name
        return ModelResponse(parts=[ToolCallPart(tool_name=name, args=args)])

    return FunctionModel(model_fn), seen


# SHORTER sits inside the band of this target; SHORT is over it by 7.
TARGET = f"اختصرها إلى {measure(SHORTER).chars} حرف"


# Every run has a size now (no size → the default share); SHORT fits this one.
FITS = f"اختصرها إلى {measure(SHORT).chars} حرف"


def _run(supabase, model, task=FITS, **targets):
    with sm.summarizer_agent.override(model=model):
        return asyncio.run(sm.run_artifact_summarizer(
            supabase,
            item_id=SOURCE_ID,
            user_message=task,
            task=task,
            user_id=OWNER,
            conversation_id=CONVO,
            message_id="msg-1",
            **targets,
        ))


EDITED = {"status": "edited", "change_summary": "أبقيت الدفعين وحذفت الشكليات.",
          "assumptions": None, "edits_applied": 0}


def test_draft_then_fix_then_saved_as_a_new_copy(saved):
    supabase = _supabase()
    target = measure(SHORTER).chars
    model, seen = _script(
        ("write_draft", {"content_md": SHORT, "target_chars": target}),
        ("edit_draft", {"edits": [{"old_text": "مشروطة بشرطين", "new_text": "مشروطة"}],
                        "target_chars": target}),
        ("final", EDITED),
    )
    out = _run(supabase, model, task=TARGET)

    assert out.result.status == "edited"
    assert out.new_item_id == "wi-new" and out.wi_seq == 9
    assert out.title == "مذكرة جوابية في الدعوى — نسخة مختصرة"
    # the tools reported exact counts back to the model
    assert seen[0].startswith("Draft saved.\nLength of the draft:")
    assert f"OVER the target of {target} characters by 7" in seen[0]
    assert "Current draft:\n" + SHORTER in seen[1]
    assert "WITHIN the target band" in seen[1]
    assert out.target_chars == target and "تنبيه" not in out.length_line
    # the copy holds the final draft; the source row was never written
    [ins] = saved.inserts
    assert ins["content_md"] == SHORTER
    assert ins["source_id"] == SOURCE_ID and ins["message_id"] == "msg-1"
    assert supabase.log == []
    assert saved.refs == [(SOURCE_ID, "wi-new")]
    # lengths come from code, on the real text
    assert out.before == measure(ORIGINAL) and out.after == measure(SHORTER)
    assert out.length_line.startswith(f"الطول قبل: {measure(ORIGINAL).chars} حرفاً")


def test_count_length_without_text_measures_the_draft(saved):
    model, seen = _script(
        ("count_length", {}),
        ("write_draft", {"content_md": SHORT}),
        ("count_length", {"target_words": 5}),
        ("final", EDITED),
    )
    _run(_supabase(), model)
    assert seen[0].startswith("Length of the original document:")
    assert seen[2].startswith("Length of the current draft:")
    assert "OVER the target of 5 words" in seen[2]


def test_edit_draft_before_any_draft_is_retried(saved):
    model, seen = _script(
        ("edit_draft", {"edits": [{"old_text": "x", "new_text": "y"}]}),
        ("write_draft", {"content_md": SHORT}),
        ("final", EDITED),
    )
    out = _run(_supabase(), model)
    assert "call write_draft first" in seen[0]
    assert out.new_item_id == "wi-new"


def test_a_draft_not_shorter_than_the_original_saves_nothing(saved):
    model, _ = _script(
        ("write_draft", {"content_md": ORIGINAL + "\nزيادة"}),
        *[("final", EDITED)] * (sm.BAND_RETRIES + 1),
    )
    out = _run(_supabase(), model)
    assert out.result.status == "failed" and out.new_item_id is None
    assert "لم تنتج نسخة أقصر" in out.result.change_summary
    assert saved.inserts == []


def test_no_change_saves_nothing_and_keeps_the_count(saved):
    model, _ = _script(("final", {"status": "no_change",
                                  "change_summary": "المستند أقصر من المطلوب أصلاً.",
                                  "assumptions": None, "edits_applied": 0}))
    out = _run(_supabase(), model, task="اختصرها إلى 90000 حرف")
    assert out.result.status == "no_change" and out.new_item_id is None
    assert out.before == measure(ORIGINAL)
    assert saved.inserts == []


def test_edited_without_a_draft_saves_nothing(saved):
    model, _ = _script(("final", EDITED))
    out = _run(_supabase(), model)
    assert out.result.status == "failed" and saved.inserts == []


def test_search_reports_are_refused_without_a_model_call(saved):
    def boom(*_a, **_k):
        raise AssertionError("the model must not be called")

    out = _run(_supabase({**ROW, "kind": "agent_search"}), FunctionModel(boom))
    assert out.result.status == "failed"
    assert "تقرير بحث" in out.result.change_summary
    assert saved.inserts == []


def test_another_users_item_reads_as_missing(saved):
    def boom(*_a, **_k):
        raise AssertionError("the model must not be called")

    out = _run(_supabase({**ROW, "user_id": "user-B"}), FunctionModel(boom))
    assert out.result.status == "failed"
    assert "غير موجود" in out.result.change_summary


def test_copy_title_is_not_doubled():
    assert sm.copy_title("مذكرة") == "مذكرة — نسخة مختصرة"
    assert sm.copy_title("مذكرة — نسخة مختصرة") == "مذكرة — نسخة مختصرة"
    assert sm.copy_title("") == "مستند — نسخة مختصرة"


def test_insert_copy_keeps_metadata_and_marks_the_source(monkeypatch):
    captured: dict = {}

    def fake_create(_sb, user_id, **kw):
        captured.update(kw, user_id=user_id)
        return {"item_id": "wi-new"}

    import backend.app.services.workspace_service as ws
    monkeypatch.setattr(ws, "create_workspace_item", fake_create)
    sm._insert_copy(object(), source=ROW, source_id=SOURCE_ID, user_id=OWNER,
                    conversation_id=CONVO, message_id="msg-1", content_md=SHORT)
    assert captured["kind"] == "agent_writing" and captured["created_by"] == "agent"
    assert captured["metadata"] == {"subtype": "defense_brief", "exhibits": [1],
                                    "summarized_from": SOURCE_ID}
    assert captured["agent_family"] == "writing"
    assert captured["title"] == "مذكرة جوابية في الدعوى — نسخة مختصرة"
    assert ROW["metadata"]["revised_from"] == "old"  # the source dict is untouched


def test_finishing_outside_the_band_is_sent_back_by_code(saved):
    model, seen = _script(
        ("write_draft", {"content_md": SHORT}),
        ("final", EDITED),  # still 7 over → refused by code
        ("edit_draft", {"edits": [{"old_text": "مشروطة بشرطين", "new_text": "مشروطة"}]}),
        ("final", EDITED),
    )
    out = _run(_supabase(), model, task=TARGET)
    assert seen[1].startswith("Not finished — the draft is outside the requested length")
    assert "OVER the target" in seen[1]
    [ins] = saved.inserts
    assert ins["content_md"] == SHORTER
    assert out.result.status == "edited"


def test_after_the_retries_the_draft_is_kept_and_flagged(saved):
    model, seen = _script(
        ("write_draft", {"content_md": SHORT}),
        *[("final", EDITED)] * (sm.BAND_RETRIES + 1),
    )
    out = _run(_supabase(), model, task=TARGET)
    assert sum(x.startswith("Not finished") for x in seen) == sm.BAND_RETRIES
    assert out.new_item_id == "wi-new"
    assert "تنبيه: النسخة أطول من المطلوب" in out.length_line
    assert "بـ7." in out.length_line



def test_the_target_is_read_from_the_request_and_injected(saved):
    captured: list[str] = []

    def model_fn(messages, info: AgentInfo):
        captured.append(str(messages[0]))
        return ModelResponse(parts=[ToolCallPart(
            tool_name=info.output_tools[0].name,
            args={"status": "no_change", "change_summary": "لا شيء", "edits_applied": 0},
        )])

    out = _run(_supabase(), FunctionModel(model_fn), task="اختصرها إلى ٥٠ كلمة")
    assert out.result.status == "no_change"
    assert "Length the user asked for (fixed by code): 50 words" in captured[0]
    assert "words now →" in captured[0]


def test_stray_cjk_is_removed_from_the_summary(saved):
    dirty = {**EDITED, "change_summary": "حُذفت الديباجة وال闭幕 والتوقيع."}
    model, _ = _script(("write_draft", {"content_md": SHORT}), ("final", dirty))
    out = _run(_supabase(), model)
    assert out.result.change_summary == "حُذفت الديباجة وال والتوقيع."


def test_the_routers_pinned_number_wins_over_the_text(saved):
    captured: list[str] = []

    def model_fn(messages, info: AgentInfo):
        captured.append(str(messages[0]))
        return ModelResponse(parts=[ToolCallPart(
            tool_name=info.output_tools[0].name,
            args={"status": "no_change", "change_summary": "لا شيء", "edits_applied": 0},
        )])

    # «٥٠٠٠ كلمة … عفوا ٥٠٠٠ حرف»: the router pins the corrected unit itself.
    out = _run(_supabase(), FunctionModel(model_fn),
               task="اختصرها ٥٠٠٠ كلمة", target_chars=120)
    assert "Length the user asked for (fixed by code): 120 characters" in captured[0]
    assert out.result.status == "no_change"


def test_a_pinned_number_holds_the_loop(saved):
    model, seen = _script(
        ("write_draft", {"content_md": SHORT}),
        ("final", EDITED),
        ("edit_draft", {"edits": [{"old_text": "مشروطة بشرطين", "new_text": "مشروطة"}]}),
        ("final", EDITED),
    )
    out = _run(_supabase(), model, task="لخصها", target_chars=measure(SHORTER).chars)
    assert seen[1].startswith("Not finished")
    assert out.target_chars == measure(SHORTER).chars and out.target_words is None


def test_characters_win_when_both_are_pinned(saved):
    model, _ = _script(("write_draft", {"content_md": SHORTER}), ("final", EDITED))
    out = _run(_supabase(), model, target_chars=measure(SHORTER).chars, target_words=3)
    assert out.target_chars == measure(SHORTER).chars and out.target_words is None


# ── size (owner 2026-12-16: the router asks 70 / 50 / 30 % when no size) ──

def test_resolve_size_order():
    r = sm.resolve_size
    assert r(task="لخصها") == (None, None, None)
    # what the router pins wins, characters before words before a share
    assert r(task="x", target_chars=5000, target_words=800) == (5000, None, None)
    assert r(task="x", target_words=800, target_percent=50) == (None, 800, None)
    assert r(task="x", target_percent=50) == (None, None, 50)
    assert r(task="x", target_percent=100) == (None, None, None)
    # nothing pinned → the task text: a named count before a share
    assert r(task="لخصها 50% منها يعني 8000 حرف") == (8000, None, None)
    assert r(task="لخّصها إلى 50% من حجمها الحالي") == (None, None, 50)
    # a re-adjustment carries only the new words → no size → ask again
    assert r(task="اختصرتها جدا") == (None, None, None)


def test_size_question_counts_in_code():
    text, chips = sm.size_question(_supabase(), item_id=SOURCE_ID, user_id=OWNER,
                                   conversation_id=CONVO)
    chars = measure(ORIGINAL).chars
    assert f"الحجم الحالي (محسوب): {chars} حرفاً" in text
    assert [c["kind"] for c in chips] == ["answer"] * 3
    assert [c["prompt"] for c in chips] == [
        f"لخّصها إلى {p}% من حجمها الحالي" for p in (70, 50, 30)
    ]
    assert [c["label"] for c in chips] == ["70% من حجمها", "50% من حجمها", "30% من حجمها"]
    # label and prompt read as a share, never as a named count («الأولى» → label)
    from agents.artifact_editor.length import parse_percent, parse_target
    for c, p in zip(chips, (70, 50, 30)):
        for text in (c["label"], c["prompt"]):
            assert parse_target(text) == (None, None) and parse_percent(text) == p


def test_size_question_for_a_missing_item_has_no_chips():
    text, chips = sm.size_question(_supabase(None), item_id=SOURCE_ID, user_id=OWNER,
                                   conversation_id=CONVO)
    assert chips == [] and "غير موجود" in text


def test_a_share_becomes_characters_and_keeps_the_formal_parts(saved):
    captured: list[str] = []

    def model_fn(messages, info: AgentInfo):
        captured.append(str(messages[0]))
        return ModelResponse(parts=[ToolCallPart(
            tool_name=info.output_tools[0].name,
            args={"status": "no_change", "change_summary": "لا شيء", "edits_applied": 0},
        )])

    _run(_supabase(), FunctionModel(model_fn), task="لخّصها إلى 50% من حجمها الحالي")
    half = round(measure(ORIGINAL).chars * 50 / 100)
    assert f"Size the user chose: 50% of the original = {half} characters" in captured[0]
    assert "KEEP the formal parts" in captured[0]


def test_a_pinned_share_is_held_by_the_loop_and_named_in_the_warning(saved):
    model, seen = _script(
        ("write_draft", {"content_md": SHORT}),
        *[("final", EDITED)] * (sm.BAND_RETRIES + 1),
    )
    out = _run(_supabase(), model, target_percent=2)
    assert out.target_percent == 2
    assert out.target_chars == round(measure(ORIGINAL).chars * 2 / 100)
    assert seen[1].startswith("Not finished")
    assert "% من الأصل" in out.length_line


def test_no_size_at_all_falls_back_to_the_default_share(saved):
    model, seen = _script(
        ("write_draft", {"content_md": SHORT}),
        *[("final", EDITED)] * (sm.BAND_RETRIES + 1),
    )
    out = _run(_supabase(), model, task="لخصها")
    assert out.target_percent == sm.DEFAULT_PERCENT == 50
    assert out.target_chars == round(measure(ORIGINAL).chars * 50 / 100)
    assert "UNDER the 90% band" in seen[0]  # a band exists: SHORT is far under half
    assert seen[1].startswith("Not finished")


def test_a_size_at_or_above_the_document_is_decided_before_any_model_call(saved):
    def never(messages, info):  # pragma: no cover — must not run
        raise AssertionError("the model must not be called")

    out = _run(_supabase(), FunctionModel(never), target_chars=measure(ORIGINAL).chars)
    assert out.result.status == "no_change"
    assert "في حدود الطول المطلوب" in out.result.change_summary
    assert out.before == measure(ORIGINAL) and saved.inserts == []


def test_a_broken_run_keeps_the_last_whole_draft(saved):
    calls = {"n": 0}

    def model_fn(messages, info: AgentInfo):
        calls["n"] += 1
        if calls["n"] == 1:
            return ModelResponse(parts=[ToolCallPart(
                tool_name="write_draft", args={"content_md": SHORT},
            )])
        raise RuntimeError("provider went away")

    out = _run(_supabase(), FunctionModel(model_fn))
    assert out.result.status == "edited" and out.new_item_id == "wi-new"
    assert "آخر مسودة" in out.result.change_summary
    [ins] = saved.inserts
    assert ins["content_md"] == SHORT


def test_a_broken_run_before_any_draft_saves_nothing(saved):
    def model_fn(messages, info: AgentInfo):
        raise RuntimeError("provider went away")

    out = _run(_supabase(), FunctionModel(model_fn))
    assert out.result.status == "failed" and saved.inserts == []
