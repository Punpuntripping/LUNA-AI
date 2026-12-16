"""Chips under the router's own reply (.claude/plans/editor_summarize.md).

A router tool (``summarize_artifact`` with no size) builds next-step chips in
code into ``RouterDeps.pending_next_steps``; ``run_router`` copies them onto
``RouterRunResult.next_steps``; ``orchestrator._route`` shows them as ONE
``next_steps`` event after the last ``token`` and before ``done`` — under a
direct ``ChatResponse`` only, never under a dispatch.

* the real ``_route`` is driven with ``run_router`` stubbed (the harness of
  ``agents/router/tests/test_attachment_agent_router.py``);
* ``run_router`` itself is driven with ``router_agent.run`` stubbed: the success
  path carries the chips, the exception fallback shows only the apology.

Offline; ``asyncio.run`` (CI has no pytest-asyncio).
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

import agents.orchestrator as orch
import agents.router.router as rr
from agents.models import ChatResponse, DispatchAgent

USER = "22222222-2222-2222-2222-222222222222"
CONVO = "33333333-3333-3333-3333-333333333333"
MSG = "44444444-4444-4444-4444-444444444444"

QUESTION = "لخصها"
REPLY = "تبغاها 50% من حجمها الحالي؟"

# The shape ``agents/artifact_editor/summarize.py::size_question`` builds.
CHIPS = [
    {"kind": "answer", "label": "70% — نحو 7,000 حرف", "prompt": "لخّصها إلى 70% من حجمها الحالي"},
    {"kind": "answer", "label": "50% — نحو 5,000 حرف", "prompt": "لخّصها إلى 50% من حجمها الحالي"},
    {"kind": "answer", "label": "30% — نحو 3,000 حرف", "prompt": "لخّصها إلى 30% من حجمها الحالي"},
]


# --------------------------------------------------------------------------- #
# _route harness
# --------------------------------------------------------------------------- #


@pytest.fixture
def route(monkeypatch):
    """``run(router_result) -> events`` through the real ``_route``.

    Everything around the router is quieted; ``_dispatch`` is a spy that yields
    only ``done``, so any ``next_steps`` event on a dispatch would be ``_route``'s.
    """
    seen: dict[str, Any] = {"welcomed": 0}

    async def _no_lock(*_a: Any, **_k: Any) -> None:
        return None

    async def _no_wait(*_a: Any, **_k: Any) -> None:
        return None

    async def _fake_dispatch(**kwargs: Any):
        seen["dispatch"] = kwargs
        yield {"type": "done", "usage": {}}

    def _welcomed(*_a: Any, **_k: Any) -> None:
        seen["welcomed"] += 1

    ctx = SimpleNamespace(
        case_memory_md=None, case_metadata=None, user_preferences=None, user_call_name=None,
        message_history=[], workspace_item_summaries=[], compaction_summary_md=None,
        conversation_memory=[], conversation_memory_md=None,
    )
    monkeypatch.setattr("agents.router.context.load_router_context", lambda *_a, **_k: ctx)
    monkeypatch.setattr("shared.workspace.preview_lock.resolve_lock_policy", _no_lock)
    monkeypatch.setattr("agents.utils.welcome.resolve_welcome", lambda *_a, **_k: None)
    monkeypatch.setattr("agents.utils.welcome.mark_welcomed", _welcomed)
    monkeypatch.setattr("agents.utils.search_first.is_search_newcomer", lambda *_a, **_k: False)
    monkeypatch.setattr(
        "backend.app.services.masking_service.persist_new_mappings", lambda *_a, **_k: None
    )
    monkeypatch.setattr(orch, "_router_extended_view", lambda *_a, **_k: None)
    monkeypatch.setattr(orch, "_record_follow_up_status", lambda *_a, **_k: None)
    monkeypatch.setattr(orch, "_wait_for_memory_writer", _no_wait)
    monkeypatch.setattr(orch, "_dispatch", _fake_dispatch)

    def run(router_result: Any) -> list[dict]:
        async def _stub_router(**_kwargs: Any) -> Any:
            return router_result

        monkeypatch.setattr("agents.router.router.run_router", _stub_router)

        async def _collect() -> list[dict]:
            return [ev async for ev in orch._route(
                question=QUESTION, supabase=object(), user_id=USER, conversation_id=CONVO,
                case_id=None, user_message_id=MSG,
            )]

        return asyncio.run(_collect())

    run.seen = seen  # type: ignore[attr-defined]
    return run


def _types(events: list[dict]) -> list[str]:
    return [e["type"] for e in events]


def _assert_plain_reply(events: list[dict]) -> None:
    """Tokens that spell the reply, then ``done`` — and no chips."""
    types = _types(events)
    assert "next_steps" not in types
    assert types[-1] == "done"
    assert set(types[:-1]) == {"token"}
    assert "".join(e["text"] for e in events if e["type"] == "token") == REPLY


# --------------------------------------------------------------------------- #
# 1-4. ChatResponse branch of _route
# --------------------------------------------------------------------------- #


def test_chips_follow_the_last_token_and_precede_done(route):
    events = route(rr.RouterRunResult(output=ChatResponse(message=REPLY), next_steps=list(CHIPS)))
    types = _types(events)

    assert types.count("next_steps") == 1
    chips_at = types.index("next_steps")
    assert set(types[:chips_at]) == {"token"}
    assert types[chips_at + 1:] == ["done"]
    assert "".join(e["text"] for e in events[:chips_at]) == REPLY
    assert events[chips_at] == {"type": "next_steps", "items": CHIPS}
    assert route.seen["welcomed"] == 1


def test_an_empty_chip_list_sends_no_next_steps_event(route):
    events = route(rr.RouterRunResult(output=ChatResponse(message=REPLY), next_steps=[]))

    _assert_plain_reply(events)


def test_a_malformed_chip_is_dropped_and_the_valid_ones_kept(route):
    mixed = [
        CHIPS[0],
        {"kind": "not-a-kind", "label": "x", "prompt": "y"},
        CHIPS[1],
        {"kind": "answer", "label": "بلا نص"},  # no prompt
        "50%",  # not a chip at all
        CHIPS[2],
    ]
    events = route(rr.RouterRunResult(output=ChatResponse(message=REPLY), next_steps=mixed))
    chips = [e for e in events if e["type"] == "next_steps"]

    assert chips == [{"type": "next_steps", "items": CHIPS}]
    assert _types(events)[-1] == "done"


@pytest.mark.parametrize(
    "router_result",
    [
        # A stub that never names next_steps (every pre-chip test builds it so).
        rr.RouterRunResult(output=ChatResponse(message=REPLY)),
        # A duck-typed result with no next_steps attribute at all.
        SimpleNamespace(
            output=ChatResponse(message=REPLY), sse_events=[], force_attach_item_ids=[],
        ),
    ],
    ids=["RouterRunResult-default", "no-attribute"],
)
def test_a_router_result_without_chips_still_replies(route, router_result):
    _assert_plain_reply(route(router_result))


# --------------------------------------------------------------------------- #
# Never under a dispatch
# --------------------------------------------------------------------------- #


def test_a_dispatch_never_shows_the_routers_chips(route):
    events = route(rr.RouterRunResult(
        output=DispatchAgent(agent_family="writing", task_label="مذكرة"),
        next_steps=list(CHIPS),
    ))

    assert "dispatch" in route.seen
    assert "next_steps" not in _types(events)
    assert _types(events) == ["agent_selected", "done"]


# --------------------------------------------------------------------------- #
# RouterRunResult / run_router
# --------------------------------------------------------------------------- #


def test_router_run_result_defaults_to_no_chips():
    a = rr.RouterRunResult(output=ChatResponse(message=REPLY))
    b = rr.RouterRunResult(output=ChatResponse(message=REPLY))

    assert a.next_steps == []
    a.next_steps.append(CHIPS[0])
    assert b.next_steps == []  # a fresh list each, never shared


class _Span:
    def __enter__(self) -> "_Span":
        return self

    def __exit__(self, *_a: Any) -> bool:
        return False

    def record_run(self, *_a: Any, **_k: Any) -> None:
        pass

    def set(self, **_k: Any) -> None:
        pass

    def set_outcome(self, *_a: Any) -> None:
        pass


def _run_router(monkeypatch, *, fail: bool) -> rr.RouterRunResult:
    """``run_router`` with a model run that fills the chip sink as the tool does."""

    async def _fake_run(_q: str, *, deps: rr.RouterDeps, **_k: Any) -> Any:
        deps.pending_next_steps[:] = list(CHIPS)
        if fail:
            raise RuntimeError("model blew up after the tool ran")
        return SimpleNamespace(
            output=ChatResponse(message=REPLY),
            usage=lambda: SimpleNamespace(requests=1, output_tokens=1),
        )

    monkeypatch.setattr(rr.router_agent, "run", _fake_run)
    monkeypatch.setattr(rr, "track_stage", lambda *_a, **_k: _Span())
    return asyncio.run(rr.run_router(
        question=QUESTION, supabase=None, user_id=USER, conversation_id=CONVO, case_id=None,
        case_memory_md=None, case_metadata=None, user_preferences=None, message_history=[],
    ))


def test_run_router_carries_the_tools_chips(monkeypatch):
    result = _run_router(monkeypatch, fail=False)

    assert isinstance(result.output, ChatResponse)
    assert result.next_steps == CHIPS


def test_a_failed_router_run_shows_only_the_apology(monkeypatch):
    result = _run_router(monkeypatch, fail=True)

    assert isinstance(result.output, ChatResponse)
    assert result.output.message.startswith("عذراً")
    assert result.next_steps == []
