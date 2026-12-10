"""The turn's time limit (agents/utils/turn_deadline.py) and the «بحث شامل» merge budget.

Owner 2026-12-10: a «بحث شامل» plan run gets 30 min (LUNA_EXTENDED_TIMEOUT_S), every
other turn keeps 900 s. message_service binds the turn's asyncio.timeout; the plan
run lifts it; the merge budgets from what is left. Offline; ``asyncio.run`` (CI has
no pytest-asyncio).
"""
from __future__ import annotations

import asyncio

import pytest

from agents.deep_search_v4.extended import wiring as W
from agents.utils import turn_deadline


def test_nothing_bound_means_nothing_to_read_or_lift():
    async def go():
        return turn_deadline.extend_to(1800), turn_deadline.seconds_left(), turn_deadline.limit_s()

    assert asyncio.run(go()) == (False, None, None)


def test_bind_reads_the_limit_and_time_left():
    async def go():
        async with asyncio.timeout(900) as cm:
            turn_deadline.bind(cm, limit_s=900)
            return turn_deadline.limit_s(), turn_deadline.seconds_left()

    limit, left = asyncio.run(go())
    assert limit == pytest.approx(900, abs=0.01)
    assert 899 < left <= 900


def test_extend_lengthens_from_the_turn_start_and_never_shortens():
    async def go():
        async with asyncio.timeout(900) as cm:
            turn_deadline.bind(cm, limit_s=900)
            lifted = turn_deadline.extend_to(1800)
            after_lift = turn_deadline.limit_s()
            shortened = turn_deadline.extend_to(600)
            return lifted, after_lift, shortened, turn_deadline.limit_s(), turn_deadline.seconds_left()

    lifted, after_lift, shortened, limit, left = asyncio.run(go())
    assert lifted is True and after_lift == pytest.approx(1800, abs=0.01)
    assert shortened is False and limit == pytest.approx(1800, abs=0.01)
    assert 1799 < left <= 1800


def test_a_lifted_turn_really_runs_past_its_first_limit():
    async def lifted():
        async with asyncio.timeout(0.05) as cm:
            turn_deadline.bind(cm, limit_s=0.05)
            assert turn_deadline.extend_to(2.0)
            await asyncio.sleep(0.2)
        return "done"

    async def not_lifted():
        async with asyncio.timeout(0.05) as cm:
            turn_deadline.bind(cm, limit_s=0.05)
            await asyncio.sleep(0.2)

    assert asyncio.run(lifted()) == "done"
    with pytest.raises(TimeoutError):
        asyncio.run(not_lifted())


def test_tasks_spawned_by_the_turn_see_it():
    async def go():
        async with asyncio.timeout(900) as cm:
            turn_deadline.bind(cm, limit_s=900)

            async def child():
                return turn_deadline.extend_to(1800)

            moved = await asyncio.create_task(child())
            return moved, turn_deadline.limit_s()

    moved, limit = asyncio.run(go())
    assert moved is True and limit == pytest.approx(1800, abs=0.01)


def test_merge_budget_is_the_turns_time_left_minus_the_reserve():
    async def go():
        async with asyncio.timeout(1000) as cm:
            turn_deadline.bind(cm, limit_s=1000)
            # ``started`` is ignored once a turn is bound: the turn's own clock decides.
            return W.merge_budget_s(0.0)

    budget = asyncio.run(go())
    assert 1000 - W.MERGE_RESERVE_S - 1 < budget <= 1000 - W.MERGE_RESERVE_S


def test_lift_uses_the_extended_setting(monkeypatch):
    from shared.config import get_settings

    monkeypatch.setattr(get_settings(), "LUNA_EXTENDED_TIMEOUT_S", 1234.0)

    async def go():
        async with asyncio.timeout(900) as cm:
            turn_deadline.bind(cm, limit_s=900)
            return W._lift_turn_limit(), turn_deadline.limit_s()

    lifted, limit = asyncio.run(go())
    assert lifted is True and limit == pytest.approx(1234, abs=0.01)


def test_the_extended_default_is_thirty_minutes():
    from shared.config import Settings

    assert Settings.model_fields["LUNA_EXTENDED_TIMEOUT_S"].default == 1800.0
    assert Settings.model_fields["LUNA_PIPELINE_TIMEOUT_S"].default == 900.0
