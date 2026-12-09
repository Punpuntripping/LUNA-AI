"""Where the assessor is started: the report publisher (every deep search, D15) and
the «بحث شامل» merge step (D17)."""
from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest

import agents.memory.search_assessor as assessor_pkg
from agents.agent_search import publisher
from agents.agent_search.models import SearchPublishInput
from agents.deep_search_v4.extended import publish as extended_publish
from agents.deep_search_v4.extended import wiring


def _agg(**kw):
    base = dict(
        synthesis_md="جواب FAKE [1]", gaps=["نقص FAKE", "no_references_after_reranker"], confidence="medium",
        log_id="", artifact=None, references=[], validation=None, ref_to_sub_queries={}, file_refs=[],
    )
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.asyncio
async def test_publish_starts_the_assessor_with_encoded_text(monkeypatch) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(assessor_pkg, "schedule_search_assessment", lambda **kw: calls.append(kw))
    monkeypatch.setattr(publisher, "decode_for_persist", lambda t: (t or "").replace("FAKE", "REAL"))
    stored: dict = {}

    def fake_create(_sb, _uid, **kw):
        stored.update(kw)
        return {"item_id": "r1", "title": kw["title"]}

    async def no_forensics(*_a, **_k):
        return None

    monkeypatch.setattr(publisher, "create_workspace_item", fake_create)
    monkeypatch.setattr(publisher, "persist_item_references", lambda *_a, **_k: None)
    monkeypatch.setattr(publisher, "_persist_forensics", no_forensics)
    monkeypatch.setattr(publisher, "track_stage", lambda *_a, **_k: contextlib.nullcontext(SimpleNamespace(set=lambda **_k: None)))

    out = await publisher.publish_search_result(
        SearchPublishInput(
            user_id="u", conversation_id="c", agg_output=_agg(), original_query="سؤال FAKE",
            detail_level="medium", message_id="m", task_label="عنوان", search_request="وجه الإشعار — مدته",
            in_extended=True,
        ),
        SimpleNamespace(supabase=object(), logger=None),
    )
    assert out.item_id == "r1"
    assert stored["content_md"] == "جواب REAL [1]"                   # stored real
    [kw] = calls
    assert kw["item_id"] == "r1" and kw["report"] == "جواب FAKE [1]"   # the model reads encoded
    assert kw["gaps"] == ["نقص FAKE"]
    assert kw["request"] == "سؤال FAKE\n\nطلب هذا البحث: وجه الإشعار — مدته"
    assert kw["report_title"] == "عنوان" and kw["message_id"] == "m"
    assert kw["shown"] is False                       # a «بحث شامل» search: its questions feed the merge


def test_a_scheduling_error_never_breaks_the_publish(monkeypatch) -> None:
    def boom(**_kw):
        raise RuntimeError("x")

    monkeypatch.setattr(assessor_pkg, "schedule_search_assessment", boom)
    inp = SearchPublishInput(user_id="u", conversation_id="c", agg_output=_agg(), original_query="q", detail_level="m")
    publisher._schedule_assessment(inp, SimpleNamespace(supabase=None), "r1", "x", "t")   # no raise


def test_extended_search_request_is_title_and_focus() -> None:
    assert extended_publish._search_request(SimpleNamespace(title="وجه الإشعار", focus="مدته")) == "وجه الإشعار — مدته"
    assert extended_publish._search_request(SimpleNamespace(title="وجه", focus="")) == "وجه"


def _report(index: int, item_id):
    return SimpleNamespace(index=index, item_id=item_id, request=SimpleNamespace(title=f"بحث {index}"))


def test_merge_step_is_started_after_the_merged_item(monkeypatch) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(assessor_pkg, "schedule_merge_assessment", lambda **kw: calls.append(kw))
    pause = SimpleNamespace(map_id="map-1", describe_query="ادرس القضية")
    merged = SimpleNamespace(synthesis_md="المدمج", merger={"angle_status": []})
    published = SimpleNamespace(merged_item_id="merged-1")
    wiring._assess_merged(
        published, merged, [_report(2, "r2"), _report(1, "r1"), _report(3, None)], pause=pause,
        supabase=None, user_id="u", conversation_id="c", case_id=None, message_id="m",
    )
    [kw] = calls
    assert kw["merged_item_id"] == "merged-1" and kw["map_id"] == "map-1"
    assert kw["reports"] == [("r1", "بحث 1"), ("r2", "بحث 2")]        # plan order, posted only
    assert kw["merger"] == {"angle_status": []} and kw["request"] == "ادرس القضية"


def test_no_merged_item_no_merge_step(monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(assessor_pkg, "schedule_merge_assessment", lambda **kw: calls.append(kw))
    pause = SimpleNamespace(map_id="map-1", describe_query="q")
    wiring._assess_merged(SimpleNamespace(merged_item_id=None), None, [], pause=pause, supabase=None,
                          user_id="u", conversation_id="c", case_id=None, message_id=None)
    assert calls == []
