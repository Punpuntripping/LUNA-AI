"""Court points — the family table, the points, the re-order, and the wiring.

``LIVE_COURTS`` is every distinct ``cases.court`` text with its ruling count,
copied from production on 2026-12-13 (41 values, 37,935 rulings). The family
table is checked against it, so a matcher that misses a spelling fails here.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.deep_search_v4.case_search import court_points as cp
from agents.deep_search_v4.case_search import search as search_mod
from agents.deep_search_v4.case_search.models import (
    ExpanderOutputV2,
    LoopState,
    TypedQuery,
)
from agents.deep_search_v4.case_search.prompts import get_expander_prompt

_LOOP = "agents.deep_search_v4.case_search.loop"

LIVE_COURTS: list[tuple[str, int]] = [
    ("التجارية", 20334),
    ("لجنة الفصل في منازعات الأوراق المالية", 2643),
    ("ديوان المظالم — الدائرة التجارية", 2625),
    ("ديوان المظالم — الدائرة الإدارية", 2189),
    ("العامة", 1474),
    ("المحكمة الإدارية العليا — ديوان المظالم", 845),
    ("الجزائية", 703),
    ("هيئة الزكاة والضريبة — اللجنة الاستئنافية الضريبية/الزكوية", 644),
    ("المحكمة الإدارية العليا — ديوان المظالم — الدائرة الأولى", 627),
    ("هيئة الزكاة والضريبة — الدائرة الأولى للفصل في مخالفات ومنازعات ضريبة القيمة المضافة في مدينة جدة", 585),
    ("هيئة الزكاة والضريبة — اللجنة الابتدائية الأولى", 533),
    ("هيئة الزكاة والضريبة — الدائرة الأولى للفصل في مخالفات ومنازعات ضريبة القيمة المضافة في مدينة الرياض", 526),
    ("هيئة الزكاة والضريبة — الدائرة الأولى للفصل في مخالفات ومنازعات ضريبة القيمة المضافة في مدينة الدمام", 455),
    ("هيئة الزكاة والضريبة — اللجنة الاستئنافية", 420),
    ("هيئة الزكاة والضريبة — اللجنة الابتدائية الثانية", 363),
    ("المحكمة الإدارية العليا — ديوان المظالم — الدائرة الثانية", 261),
    ("هيئة الزكاة والضريبة — الدائرة الأولى للفصل في مخالفات ومنازعات ضريبة الدخل في مدينة الرياض", 260),
    ("هيئة الزكاة والضريبة — الدائرة الأولى للفصل في مخالفات ومنازعات ضريبة الدخل في مدينة الدمام", 252),
    ("الهيئة العليا لتسوية الخلافات العمالية — الدائرة الثانية", 247),
    ("الهيئة العليا لتسوية الخلافات العمالية — الدائرة الأولى", 227),
    ("لجان الفصل في المنازعات والمخالفات التأمينية", 225),
    ("هيئة الزكاة والضريبة — الدائرة الثانية للفصل في مخالفات ومنازعات ضريبة الدخل في مدينة الرياض", 198),
    ("هيئة الزكاة والضريبة — الدائرة الأولى للفصل في مخالفات ومنازعات ضريبة الدخل في مدينة جدة", 189),
    ("هيئة الزكاة والضريبة — لجنة الفصل الضريبي/الزكوي", 172),
    ("ديوان المظالم — الدائرة الجزائية", 165),
    ("هيئة الزكاة والضريبة — اللجنة الابتدائية الثالثة", 149),
    ("العليا", 124),
    ("هيئة الزكاة والضريبة — الدائرة الاستئنافية الأولى لمخالفات ومنازعات الزكاة وضريبة الدخل في مدينة الرياض", 114),
    ("الاستئناف", 106),
    ("لجنة النظر في دعاوى براءات الاختراع", 64),
    ("لجنة النظر في مخالفات نظام حماية حقوق المؤلف", 60),
    ("هيئة الزكاة والضريبة — الدائرة الثالثة للفصل في مخالفات ومنازعات ضريبة الدخل في مدينة الرياض", 50),
    ("العمالية", 35),
    ("هيئة الزكاة والضريبة — الدائرة الاستئنافية الأولى لمخالفات ومنازعات ضريبة القيمة المضافة والسلع الانتقائية في مدينة الرياض", 32),
    ("هيئة الزكاة والضريبة — الدائرة الثانية للفصل في مخالفات ومنازعات ضريبة القيمة المضافة في مدينة الرياض", 14),
    ("هيئة الزكاة والضريبة — الدائرة الثالثة للفصل في مخالفات ومنازعات ضريبة القيمة المضافة في مدينة الرياض", 10),
    ("وزارة العدل — مجموعة الأحكام القضائية", 8),
    ("المحكمة الجزائية المتخصصة", 4),
    ("", 1),
    ("العليا -  الهيئة الدائمة", 1),
    ("التجارية الثالثة", 1),
]

COMMERCIAL = "القضاء التجاري"
ADMIN = "القضاء الإداري"
CRIMINAL = "القضاء الجنائي"
LABOUR = "القضاء العمالي"
GENERAL = "القضاء العام"
IP = "لجان الملكية الفكرية"

GRIEVANCES_CRIMINAL = "ديوان المظالم — الدائرة الجزائية"
GRIEVANCES_COMMERCIAL = "ديوان المظالم — الدائرة التجارية"
SUPREME_ADMIN = "المحكمة الإدارية العليا — ديوان المظالم"
SUPREME = "العليا"
LABOUR_HIGH_BODY = "الهيئة العليا لتسوية الخلافات العمالية — الدائرة الأولى"


# -- (1) The family table against the live court texts --------------------------


def test_the_fixture_is_the_whole_corpus():
    assert sum(n for _c, n in LIVE_COURTS) == cp.CORPUS_TOTAL == 37_935


@pytest.mark.parametrize("family", list(cp.COURT_FAMILIES))
def test_each_family_matches_exactly_its_rulings(family):
    size, belongs = cp.COURT_FAMILIES[family]
    assert sum(n for court, n in LIVE_COURTS if belongs(court)) == size


def test_the_live_spellings_of_each_named_court_are_in_the_fixture():
    courts = {c for c, _n in LIVE_COURTS}
    for text in (GRIEVANCES_CRIMINAL, GRIEVANCES_COMMERCIAL, SUPREME_ADMIN, SUPREME, LABOUR_HIGH_BODY):
        assert text in courts


def test_supreme_courts_are_the_two_supreme_bodies_only():
    supreme = {c: n for c, n in LIVE_COURTS if cp._is_supreme(c)}
    assert sum(supreme.values()) == 125 + 1_733
    assert LABOUR_HIGH_BODY not in supreme          # «الهيئة العليا…» is a labour body
    assert "الاستئناف" not in supreme


# -- (2) The points -------------------------------------------------------------


def test_points_follow_the_measured_formula():
    assert cp.match_points(LABOUR) == pytest.approx(0.0647, abs=5e-4)
    assert cp.match_points(CRIMINAL) == pytest.approx(0.0566, abs=5e-4)
    assert cp.match_points(GENERAL) == pytest.approx(0.0487, abs=5e-4)
    assert cp.match_points(ADMIN) == pytest.approx(0.0260, abs=5e-4)
    assert cp.match_points(COMMERCIAL) == pytest.approx(0.0075, abs=5e-4)
    assert cp.match_points(IP) == cp.MATCH_CAP == 0.08          # capped
    assert cp.match_points("محكمة غير معروفة") == 0.0


def test_the_smaller_the_family_the_bigger_its_points():
    by_size = sorted(cp.COURT_FAMILIES, key=lambda f: cp.COURT_FAMILIES[f][0])
    points = [cp.match_points(f) for f in by_size]
    assert points == sorted(points, reverse=True)


def test_no_named_family_means_no_points_at_all():
    for court, _n in LIVE_COURTS:
        assert cp.court_points(court, []) == 0.0
    assert cp.court_points(SUPREME, ["محكمة غير معروفة"]) == 0.0


def test_a_ruling_of_another_court_gets_nothing():
    assert cp.court_points("التجارية", [LABOUR]) == 0.0
    assert cp.court_points("", [LABOUR]) == 0.0
    assert cp.court_points(None, [LABOUR]) == 0.0


def test_the_grievances_criminal_circuit_is_criminal_and_administrative():
    assert cp.court_points(GRIEVANCES_CRIMINAL, [CRIMINAL]) == cp.match_points(CRIMINAL)
    assert cp.court_points(GRIEVANCES_CRIMINAL, [ADMIN]) == cp.match_points(ADMIN)
    # both named → the larger value, once
    assert cp.court_points(GRIEVANCES_CRIMINAL, [ADMIN, CRIMINAL]) == cp.match_points(CRIMINAL)


def test_the_grievances_commercial_circuit_is_commercial_and_administrative():
    assert cp.court_points(GRIEVANCES_COMMERCIAL, [COMMERCIAL]) == cp.match_points(COMMERCIAL)
    assert cp.court_points(GRIEVANCES_COMMERCIAL, [ADMIN]) == cp.match_points(ADMIN)
    assert cp.court_points(GRIEVANCES_COMMERCIAL, [COMMERCIAL, ADMIN]) == cp.match_points(ADMIN)


def test_supreme_points_stack_on_match_points():
    assert cp.court_points(SUPREME_ADMIN, [ADMIN]) == pytest.approx(
        cp.match_points(ADMIN) + cp.SUPREME_POINTS
    )
    # a supreme ruling in a search for another court still gets its own points
    assert cp.court_points(SUPREME_ADMIN, [LABOUR]) == cp.SUPREME_POINTS == 0.02
    assert cp.court_points(SUPREME, [CRIMINAL]) == cp.SUPREME_POINTS
    assert cp.court_points(LABOUR_HIGH_BODY, [LABOUR]) == cp.match_points(LABOUR)


# -- (3) The re-order -----------------------------------------------------------


def _row(case_id: str, score: float, court: str) -> dict:
    return {
        "case_id": case_id, "topic_ref": f"T-{case_id}", "topic_index": 0,
        "topic_text": f"موضوع {case_id}", "attrs": {}, "score": score, "kind": "principle",
        "case_ref": f"REF-{case_id}", "court": court, "city": "الرياض",
        "court_level": "first_instance", "case_number": "1", "date_hijri": "1445/01/01",
        "short_summary": "ملخص",
    }


def _cands(*rows: dict):
    return search_mod.group_topic_rows(list(rows), "principle")


def test_a_matching_ruling_inside_the_points_moves_up():
    cands = _cands(
        _row("com1", 0.70, "التجارية"),
        _row("com2", 0.68, "التجارية"),
        _row("lab1", 0.65, "العمالية"),          # 0.65 + 0.065 = 0.715 → first
        _row("lab2", 0.60, "العمالية"),          # 0.60 + 0.065 = 0.665 → still last
    )
    out, promoted = cp.apply_court_points(cands, [LABOUR], top_n=2)

    assert [c.case_id for c in out] == ["lab1", "com1", "com2", "lab2"]
    assert [c.rank for c in out] == [1, 2, 3, 4]
    assert promoted == 1                                           # lab1 entered the top 2
    # the raw similarity is never rewritten
    assert {c.case_id: c.score for c in out} == {"com1": 0.70, "com2": 0.68, "lab1": 0.65, "lab2": 0.60}
    assert out[0].row["score"] == 0.65


def test_no_named_family_returns_the_same_list_untouched():
    cands = _cands(_row("com1", 0.70, "التجارية"), _row("lab1", 0.69, "العمالية"))
    out, promoted = cp.apply_court_points(cands, [], top_n=15)
    assert out is cands and promoted == 0
    assert [c.rank for c in out] == [1, 2]


def test_nothing_to_move_returns_the_same_list():
    cands = _cands(_row("lab1", 0.70, "العمالية"), _row("com1", 0.50, "التجارية"))
    out, promoted = cp.apply_court_points(cands, [LABOUR], top_n=15)
    assert out is cands and promoted == 0


def test_equal_totals_keep_their_similarity_order():
    cands = _cands(
        _row("lab1", 0.70, "العمالية"),
        _row("lab2", 0.70, "العمالية"),
        _row("com1", 0.69, "التجارية"),
    )
    out, _ = cp.apply_court_points(cands, [LABOUR], top_n=15)
    assert [c.case_id for c in out] == ["lab1", "lab2", "com1"]


# -- (4) What the expander may output -------------------------------------------


def test_courts_default_to_empty():
    assert ExpanderOutputV2(queries=[]).courts == []
    assert ExpanderOutputV2.model_validate({"queries": []}).courts == []


@pytest.mark.parametrize(
    "raw, expected",
    [
        ([LABOUR], [LABOUR]),
        (LABOUR, [LABOUR]),                                   # a bare string
        (f'["{CRIMINAL}", "{ADMIN}"]', [CRIMINAL, ADMIN]),    # a JSON-stringified list
        ([f"  {LABOUR} "], [LABOUR]),                         # stray spaces
        (["محكمة غير معروفة", LABOUR], [LABOUR]),             # unknown names are dropped
        ([LABOUR, LABOUR], [LABOUR]),                         # no repeats
        ([LABOUR, CRIMINAL, ADMIN], [LABOUR, CRIMINAL]),      # at most two
        ("", []), (None, []), ([None, 3], []), ({"a": 1}, []),
    ],
)
def test_courts_are_cleaned_never_rejected(raw, expected):
    out = ExpanderOutputV2.model_validate({"queries": [], "courts": raw})
    assert out.courts == expected


def test_the_prompt_lists_exactly_the_family_names():
    prompt = get_expander_prompt("prompt_4")
    for family in cp.COURT_FAMILIES:
        assert f"| «{family}» |" in prompt
    rows = [line for line in prompt.splitlines() if line.startswith("| «")]
    assert len(rows) == len(cp.COURT_FAMILIES)       # no name in the prompt that the table lacks
    assert '"courts": ["..."]' in prompt
    # the older prompts are left as they were
    assert '"courts"' not in get_expander_prompt("prompt_3")


# -- (5) The wiring in the search node ------------------------------------------


class _Ctx:
    def __init__(self, state, deps) -> None:
        self.state = state
        self.deps = deps


_WINDOW_ROWS = [
    _row("com1", 0.70, "التجارية"),
    _row("com2", 0.68, "التجارية"),
    _row("lab1", 0.65, "العمالية"),
]


async def _run_search_node(case_search_deps, courts: list[str], *, enabled: bool = True) -> LoopState:
    from agents.deep_search_v4.case_search.loop import SectionedSearchNode

    state = LoopState(focus_instruction="سؤال", user_context="", expander_prompt_key="prompt_4")
    state.expander_output_v2 = ExpanderOutputV2(
        queries=[TypedQuery(text="فصل العامل دون سبب مشروع", channel="principle", rationale="سبب")],
        courts=courts,
    )
    case_search_deps.mock_results = {"case_topics": {"principle": [dict(r) for r in _WINDOW_ROWS]}}
    case_search_deps._log_id = ""
    with (
        patch(
            "agents.utils.embeddings.embed_regulation_queries_alibaba",
            new=AsyncMock(side_effect=lambda qs: [[0.0] * 8 for _ in qs]),
        ),
        patch("shared.config.get_settings",
              lambda: SimpleNamespace(CASE_COURT_POINTS_ENABLED=enabled)),
    ):
        await SectionedSearchNode().run(_Ctx(state, case_search_deps))
    return state


@pytest.mark.asyncio
async def test_the_node_reorders_the_reranker_payload_for_a_named_court(case_search_deps):
    state = await _run_search_node(case_search_deps, [LABOUR])

    (_q, payload), = state.per_query_candidates
    assert [c.case_id for c in payload] == ["lab1", "com1", "com2"]
    assert [c.rank for c in payload] == [1, 2, 3]
    assert [c.case_id for c in state.channel_candidates["principle"]] == ["lab1", "com1", "com2"]
    assert state.all_search_results[0].raw_markdown.index("العمالية") < \
        state.all_search_results[0].raw_markdown.index("التجارية")
    # retrieval telemetry is still what the database returned
    assert state.search_max_score == pytest.approx(0.70)


@pytest.mark.asyncio
async def test_the_node_leaves_the_order_alone_without_a_named_court(case_search_deps):
    state = await _run_search_node(case_search_deps, [])
    (_q, payload), = state.per_query_candidates
    assert [c.case_id for c in payload] == ["com1", "com2", "lab1"]


@pytest.mark.asyncio
async def test_the_flag_turns_the_points_off(case_search_deps):
    state = await _run_search_node(case_search_deps, [LABOUR], enabled=False)
    (_q, payload), = state.per_query_candidates
    assert [c.case_id for c in payload] == ["com1", "com2", "lab1"]


@pytest.mark.asyncio
async def test_a_failed_expander_falls_back_with_no_courts(case_search_deps):
    from agents.deep_search_v4.case_search.loop import SectionedExpanderNode

    agent = MagicMock()
    agent.run = AsyncMock(side_effect=RuntimeError("boom"))
    state = LoopState(focus_instruction="سؤال", user_context="", expander_prompt_key="prompt_4")
    case_search_deps._log_id = ""
    with patch(f"{_LOOP}.create_expander_agent", return_value=agent):
        await SectionedExpanderNode().run(_Ctx(state, case_search_deps))
    assert state.expander_output_v2.courts == []
