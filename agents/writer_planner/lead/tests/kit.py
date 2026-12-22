"""Shared pieces for the writer-lead tests: a scripted planner, a scripted writer,
and one conversation of invented data."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

import agents.utils.writer_lead_flags as flags
from agents.models import MajorAgentInput
from agents.writer.models import WriterLLMOutput
from agents.writer_planner.lead import agent as lead_agent
from agents.writer_planner.lead import runner as lead_runner
from agents.writer_planner.lead.tests.fake_db import FakeDB

USER, CONV = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
MEMO = (
    "# مذكرة جوابية\n\n## الوقائع\nتأخر التسليم 40 يوماً.\n\n## الرد على مطالبة التأخير\n"
    "المطالبة بمبلغ 212,000 ريال لا سند لها.\n\n## الرد على مطالبة المليون\nالمطالبة بمليون ريال مبالغ فيها.\n\n"
    "## الطلبات\n1. رفض الدعوى."
)
SHORT = "## الطلبات\n1. رفض الدعوى."


def item(item_id: str, **kw) -> dict:
    return {
        "item_id": item_id, "user_id": USER, "conversation_id": CONV, "kind": "agent_writing",
        "title": "مذكرة جوابية", "content_md": MEMO, "summary": "رد على مطالبتين", "agent_family": "writing",
        "metadata": {"subtype": "memo", "research_item_ids": ["rep"]}, **kw,
    }


def three_drafts() -> list[dict]:
    """rep = WI-1, then one document with drafts d1, d2, d3 = WI-2, WI-3, WI-4."""
    return [
        item("rep", kind="agent_search", title="بحث التأخير", content_md="نتيجة البحث", metadata={}),
        item("d1"),
        item("d2", draft_thread_id="d1", based_on_item_id="d1", change_label="ملخّصة إلى النصف", content_md=SHORT),
        item("d3", draft_thread_id="d1", based_on_item_id="d2", change_label="تصحيح الاسم", content_md=SHORT + "\n"),
    ]


def question(qid: str, **kw) -> dict:
    return {
        "question_id": qid, "user_id": USER, "conversation_id": CONV, "text": "هل سُلّمت البضاعة كاملة؟",
        "kind": "fact", "priority": 3, "options": [], "seq": 1, "message_id": "m0", **kw,
    }


class Planner:
    """Plays the given tool calls and keeps what the model was shown."""

    def __init__(self, *steps) -> None:
        self.steps, self.prompts, self.messages = list(steps), [], []

    def __call__(self, messages, info):
        self.prompts.append(messages[-1].instructions or "")
        self.messages.append(messages)
        name, args = self.steps.pop(0)
        return ModelResponse(parts=[ToolCallPart(name, json.dumps(args, ensure_ascii=False))])


def decide(action: str, **kw):
    return ("writer_decision", {"action": action, **kw})


def job(**kw) -> dict:
    return {"intent_ar": "مذكرة", "subtype": "memo", **kw}


class Desk:
    """One test's world. ``run`` is one turn of the lead planner."""

    def __init__(self, monkeypatch, db: FakeDB, *steps, write=None, paid: bool = True) -> None:
        self.db, self.planner = db, Planner(*steps)
        self.packages: list = []
        self.events: list[dict] = []
        monkeypatch.setattr(lead_agent, "get_agent_model", lambda *_a, **_k: FunctionModel(self.planner.__call__))

        async def _write(package, _deps):
            self.packages.append(package)
            if write is not None:
                return write(package)
            return WriterLLMOutput(
                title_ar=f"مستند {package.subtype}", confidence="high", chat_summary="كُتب المستند.",
                sections=[{"heading_ar": "الموضوع", "body_md": "نص جديد"}],
            )

        async def _access(*_a, **_k):
            return SimpleNamespace(allowed=paid, plan_id="x", event_payload=lambda f: {"feature": f})

        monkeypatch.setattr(lead_runner, "handle_writer_turn", _write)
        monkeypatch.setattr("shared.quota.paid_feature_access", _access)

    def run(self, message: str, *, turn: dict | None = None, attached=(), **kw):
        on = flags._TURN_ON.set(True)
        sent = flags.set_writer_turn(**(turn or {}))
        try:
            return asyncio.run(lead_runner.handle_writer_lead_turn(
                MajorAgentInput(
                    describe_query=message, task_label="", user_id=USER, conversation_id=CONV,
                    attached_items=list(attached), **kw.pop("input", {}),
                ),
                self.db, assistant_message_id=kw.pop("assistant_message_id", "a1"), user_message_id="u1",
                emit_sse=self.events.append, **kw,
            ))
        finally:
            flags._TURN.reset(sent)
            flags._TURN_ON.reset(on)

    @property
    def session(self) -> dict:
        rows = self.db.rows("writer_sessions")
        return rows[0] if rows else {}


SHEET = {"client_features": ["writer_questions"]}


def ask(*questions, **kw):
    return ("ask_writer_questions", {"before": "summarize", "questions": list(questions), **kw})
