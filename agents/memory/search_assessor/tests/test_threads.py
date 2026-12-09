"""The conversation's threads (plan §3, §8.2)."""
from __future__ import annotations

from agents.memory.angle_mapper.tests.fake_supabase import FakeSupabase
from agents.memory.search_assessor import threads as threads_mod
from agents.memory.search_assessor.store import THREADS_TABLE
from agents.memory.search_assessor.threads import load_threads, side_label, thread_cards

from .helpers import CONV, MAP_A, MAP_B, USER


def _map(map_id: str, angles: list[dict], client: dict | None = None) -> dict:
    return {
        "map": {"map_id": map_id, "user_id": USER, "client": client or {"side": "claimant", "party": "المدعي"}},
        "items": [{"item_id": f"item-{map_id[:4]}", "doc_index": 1}],
        "angles": angles,
    }


def _angle(seq: int, **kw) -> dict:
    base = {"seq": seq, "kind": "strengthen", "title": f"وجه {seq}", "for_side": "claimant", "for_party": "المدعي"}
    base.update(kw)
    return base


def test_side_label() -> None:
    client = {"side": "claimant"}
    assert side_label({"for_side": "claimant", "for_party": "المدعي"}, client) == "لصالح الموكّل"
    assert side_label({"for_side": "respondent", "for_party": "الشركة"}, client) == "لصالح الشركة"
    assert side_label({"for_side": "respondent", "for_party": "الشركة"}, {"side": "unknown"}) == "لصالح الشركة"
    assert side_label({"for_side": "", "for_party": ""}, client) == ""


def test_thread_cards_number_across_maps_with_current_rows() -> None:
    maps = [_map(MAP_A, [_angle(2), _angle(1)]), _map(MAP_B, [_angle(1, kind="answer", for_side="respondent")])]
    rows = {(MAP_A, 2): {"score": 4, "lean": "for"}}
    cards = thread_cards(maps, rows)
    assert [(c.id, c.map_id, c.seq) for c in cards] == [("T1", MAP_A, 1), ("T2", MAP_A, 2), ("T3", MAP_B, 1)]
    assert (cards[0].score, cards[1].score, cards[1].lean) == (1, 4, "for")
    assert cards[2].kind == "answer" and cards[2].side == "لصالح المدعي"


def test_load_threads_reads_attachments_maps_and_rows(monkeypatch) -> None:
    db = FakeSupabase({
        "workspace_items": [
            {"item_id": "f1", "conversation_id": CONV, "user_id": USER, "kind": "attachment", "title": "لائحة",
             "summary": "ملخص", "created_at": "1", "deleted_at": None},
            {"item_id": "f2", "conversation_id": CONV, "user_id": USER, "kind": "attachment", "title": "محذوف",
             "summary": "", "created_at": "2", "deleted_at": "2026"},
            {"item_id": "r1", "conversation_id": CONV, "user_id": USER, "kind": "agent_search", "title": "تقرير",
             "created_at": "3", "deleted_at": None},
        ],
        THREADS_TABLE: [{"conversation_id": CONV, "user_id": USER, "map_id": MAP_A, "angle_seq": 1,
                         "score": 5, "lean": "against", "retired_at": None}],
    })
    seen: dict = {}

    def fake_maps(_sb, item_ids, *, user_id):
        seen["ids"] = list(item_ids)
        return [_map(MAP_A, [_angle(1)])]

    monkeypatch.setattr(threads_mod, "conversation_maps", fake_maps)
    cards, attachments = load_threads(db, CONV, USER)
    assert seen["ids"] == ["f1"]                               # live attachments only
    assert [a["title"] for a in attachments] == ["لائحة"]
    assert [(c.id, c.score, c.lean) for c in cards] == [("T1", 5, "against")]


def test_load_threads_never_raises(monkeypatch) -> None:
    def boom(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(threads_mod, "conversation_attachments", boom)
    assert load_threads(FakeSupabase(), CONV, USER) == ([], [])
