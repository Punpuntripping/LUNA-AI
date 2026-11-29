"""Generic flow — a merged «بحث شامل» answer is told which reports it merges (2026-11-28).

The merged item (``metadata.subtype='extended_synthesis'``) lists its reports in
``metadata.children``; the summarizer gets their titles as ``<merged_reports>``
and summarizes the answer as their merged answer — titles only, never WI-n: the
relation with its WI numbers is the code-written system line, so the stored
summary never repeats it. Every other item: byte-identical user message.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agents.memory import summarize
from agents.memory.artifact_summarizer import runner as summ_runner
from agents.memory.artifact_summarizer.models import ArtifactSummaryInput
from agents.memory.artifact_summarizer.prompts import SYSTEM_PROMPT_AR, build_user_message


# ── user message ─────────────────────────────────────────────────────────────


def test_no_merged_reports_is_byte_identical():
    want = (
        "<title>T</title>\n<kind>agent_search</kind>\n"
        "<describe_query>\nQ\n</describe_query>\n\n<content_md>\nBODY\n</content_md>"
    )
    assert build_user_message("Q", "T", "agent_search", "BODY") == want
    assert build_user_message("Q", "T", "agent_search", "BODY", merged_reports=[]) == want
    assert build_user_message("Q", "T", "agent_search", "BODY", merged_reports=["", " "]) == want


def test_merged_reports_block_sits_before_the_body():
    msg = build_user_message(
        "Q", "T", "agent_search", "BODY", merged_reports=["أ", "ب"],
    )
    assert "<merged_reports>\n- أ\n- ب\n</merged_reports>\n\n<content_md>" in msg
    assert msg.index("</describe_query>") < msg.index("<merged_reports>") < msg.index("<content_md>")


def test_system_prompt_rule():
    p = SYSTEM_PROMPT_AR
    assert p.count("## A merged «بحث شامل» answer") == 1
    assert "When the input has a ``<merged_reports>`` block" in p
    assert "do not summarize the reports one by one." in p
    assert "Do not list the reports or write any WI label: the system adds that link" in p
    rule = p.split("## A merged «بحث شامل» answer", 1)[1].split("## Prohibitions", 1)[0]
    assert "WI-3" not in rule and "يجمع التقارير" not in rule  # no example to copy
    assert "- ``merged_reports`` — only on a merged «بحث شامل» answer: the titles of the reports" in p
    assert "- ``merged_reports`` — only on a merged «بحث شامل» answer" in p
    # The rule sits before the prohibitions, the input list after them.
    assert p.index("## A merged «بحث شامل» answer") < p.index("## Prohibitions") < p.index("- ``merged_reports``")


def test_input_defaults_to_no_reports():
    assert ArtifactSummaryInput(describe_query="", content_md="x", title="t").merged_reports == []


# ── loader ───────────────────────────────────────────────────────────────────


class _Q:
    def __init__(self, data=None, boom=False):
        self.data, self.boom, self.calls = data or [], boom, []

    def table(self, name):
        self.calls.append(("table", name))
        return self

    def select(self, cols):
        self.calls.append(("select", cols))
        return self

    def in_(self, col, vals):
        self.calls.append(("in", col, list(vals)))
        return self

    def eq(self, col, val):
        self.calls.append(("eq", col, val))
        return self

    def is_(self, col, val):
        self.calls.append(("is", col, val))
        return self

    def execute(self):
        if self.boom:
            raise RuntimeError("db down")
        return SimpleNamespace(data=self.data)


_MERGED = {
    "item_id": "m", "wi_seq": 6, "user_id": "u", "conversation_id": "cv", "title": "M",
    "metadata": {"subtype": "extended_synthesis", "children": ["c3", "c4", "c5"]},
}


def test_lines_in_wi_order_and_drop_gone_reports():
    q = _Q(data=[  # c4 is deleted (not returned)
        {"item_id": "c5", "wi_seq": 5, "title": "ثالث"},
        {"item_id": "c3", "wi_seq": 3, "title": "أول"},
    ])
    # The merger's own order is c5, c4, c3 (eec19452's was WI-4, WI-5, WI-3).
    row = {**_MERGED, "metadata": {"subtype": "extended_synthesis", "children": ["c5", "c4", "c3"]}}
    lines = summarize._merged_report_lines(q, row, None)
    assert lines == ["أول", "ثالث"]  # titles in WI order, no WI-n
    assert ("in", "item_id", ["c5", "c4", "c3"]) in q.calls
    assert ("eq", "user_id", "u") in q.calls and ("eq", "conversation_id", "cv") in q.calls


def test_titles_go_through_the_codec():
    class _Codec:
        def encode(self, text):
            return text.replace("أول", "X")

    q = _Q(data=[{"item_id": "c3", "wi_seq": 3, "title": "أول"}])
    row = {**_MERGED, "metadata": {"subtype": "extended_synthesis", "children": ["c3"]}}
    assert summarize._merged_report_lines(q, row, _Codec()) == ["X"]


def test_not_merged_reads_nothing_and_failures_are_empty():
    q = _Q()
    assert summarize._merged_report_lines(q, {**_MERGED, "metadata": {"subtype": "legal_synthesis"}}, None) == []
    assert summarize._merged_report_lines(q, {**_MERGED, "metadata": {}}, None) == []
    assert q.calls == []
    assert summarize._merged_report_lines(_Q(boom=True), _MERGED, None) == []
    assert summarize._merged_report_lines(_Q(data=[]), _MERGED, None) == []
    assert summarize._merged_report_lines(_Q(), {**_MERGED, "user_id": ""}, None) == []


# ── runner passes the block through ──────────────────────────────────────────


def test_runner_sends_the_block(monkeypatch):
    seen: dict = {}

    class _Agent:
        async def run(self, message, usage_limits=None):
            seen["message"] = message
            raise RuntimeError("stop after capture")  # → the content fallback path

    monkeypatch.setattr(summ_runner, "create_artifact_summarizer", lambda: _Agent())
    out = asyncio.run(summ_runner.handle_artifact_summary_turn(
        ArtifactSummaryInput(
            describe_query="Q", content_md="BODY " * 100, title="T",
            merged_reports=["أ"],
        ),
        SimpleNamespace(logger=None),
    ))
    assert "<merged_reports>\n- أ\n</merged_reports>" in seen["message"]
    assert out.fallback_used is True
