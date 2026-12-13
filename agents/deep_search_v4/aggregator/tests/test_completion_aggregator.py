"""«البحث التكميلي» on the aggregator — prior reports, the rules, the alias check.

Pinned here (.claude/plans/supplementary_search.md §8, §13):

- ``completion=False`` returns the stored prompt for every key (the mode-body
  digests in ``test_prompts_mode_body_identity.py`` stay untouched), and an
  input with no ``prior_reports`` renders today's user message.
- ``with_completion`` lands right after the ``<context_blocks>`` rule in EVERY
  key, once, and composes with ``with_file_refs`` in either order.
- ``<prior_reports>`` and ``<completion_focus>`` render before
  ``<context_blocks>``, escaped.
- The runner sends the completion prompt on every LLM path of a completion turn
  (single shot, correction, DCR), and only there.
- ``find_wi_aliases`` reads ``WI-<n>`` / ``WI_<n>``; an alias that is not one of
  the prior reports is logged and the text is left alone. Nothing in the
  post-validator treats a bare ``WI-1`` as a citation.
"""
from __future__ import annotations

import asyncio
import logging

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from agents.deep_search_v4.aggregator import prompts as agg_prompts
from agents.deep_search_v4.aggregator import runner as agg_runner
from agents.deep_search_v4.aggregator.deps import AggregatorDeps
from agents.deep_search_v4.aggregator.file_refs import build_file_refs
from agents.deep_search_v4.aggregator.models import (
    AggregatorInput,
    AggregatorLLMOutput,
    PriorReport,
    Reference,
)
from agents.deep_search_v4.aggregator.postvalidator import (
    check_arabic_only,
    extract_cited_numbers,
    validate_llm_output,
)
from agents.deep_search_v4.aggregator.prompts import (
    COMPLETION_PROMPT_VERSION,
    build_aggregator_user_message,
    get_aggregator_prompt,
    with_completion,
    with_file_refs,
)
from agents.deep_search_v4.aggregator.runner import find_wi_aliases
from agents.deep_search_v4.shared.case_documents import FileRefDoc
from agents.deep_search_v4.shared.context import ContextBlock

KEYS = sorted(agg_prompts.AGGREGATOR_PROMPTS)
RULES_HEAD = "**`<prior_reports>` — this turn completes earlier searches.**"


def _reports() -> list[PriorReport]:
    return [
        PriorReport(alias="WI-1", title="مدة الإخطار", body_md="## الخلاصة\n\nتقرّر أن المدة 60 يوماً."),
        PriorReport(alias="WI-3", title="التعويض", body_md="## الخلاصة\n\nلا تعويض."),
    ]


def _ref() -> Reference:
    return Reference(n=1, source_type="article", regulation_title="نظام العمل", title="مادة", relevance="high")


# ===========================================================================
# Prompts — off is the stored prompt, on carries the rules once
# ===========================================================================


def test_prompt_version():
    assert COMPLETION_PROMPT_VERSION == "completion-v2"


@pytest.mark.parametrize("key", KEYS)
def test_off_is_the_stored_prompt(key):
    stored = agg_prompts.AGGREGATOR_PROMPTS[key]
    assert get_aggregator_prompt(key, completion=False) is stored
    assert get_aggregator_prompt(key) is stored
    assert RULES_HEAD not in stored and "<completion_focus>" not in stored
    assert get_aggregator_prompt(key, file_refs=True, completion=False) == with_file_refs(stored)


@pytest.mark.parametrize("key", KEYS)
def test_on_carries_the_rules_right_after_the_context_blocks_rule(key):
    stored = agg_prompts.AGGREGATOR_PROMPTS[key]
    on = get_aggregator_prompt(key, completion=True)
    anchor = agg_prompts._COMPLETION_ANCHOR
    assert anchor in stored
    assert on.count(RULES_HEAD) == 1
    assert on == stored.replace(anchor, anchor + agg_prompts._COMPLETION_RULES_AR, 1)
    # Right after the <context_blocks> rule, ahead of the case_document rules.
    assert on.index(anchor) + len(anchor) == on.index(RULES_HEAD) - len("- ")
    assert on.index(RULES_HEAD) < on.index("**`case_document` blocks are the exception")


@pytest.mark.parametrize("key", KEYS)
def test_composes_with_file_refs_in_either_order(key):
    stored = agg_prompts.AGGREGATOR_PROMPTS[key]
    both = get_aggregator_prompt(key, file_refs=True, completion=True)
    assert both == with_file_refs(with_completion(stored)) == with_completion(with_file_refs(stored))
    assert both.count(RULES_HEAD) == 1
    assert both.count("**Point to the part you used — file tags.**") == 1


def test_fails_safe_and_never_doubles():
    assert with_completion("a prompt with no anchor") == "a prompt with no anchor"
    once = with_completion(agg_prompts.AGGREGATOR_PROMPTS["prompt_1"])
    assert with_completion(once) == once


def test_the_rules_say_what_the_plan_says():
    rules = agg_prompts._COMPLETION_RULES_AR
    for text in (
        "<completion_focus>",
        "«في WI-1 تقرّر أن … لكن ذلك لا يصح إلا إذا …»",
        "«كما ظهر لنا في WI-1»",
        "`WI-<n>`",
        "no `[n]`",
        "Never reverse an earlier conclusion silently.",
        "`planner_brief`",
        "cite them with `[n]`",
        '`sources="7, 9"`',
    ):
        assert text in rules, text
    # Neutral: never framed as what the user asked about (D26).
    assert "asked" not in rules
    # The alias is never bracketed, and documents keep the base rule.
    assert "[WI-" not in rules
    on = get_aggregator_prompt("prompt_1", completion=True)
    assert "never by its `WI-N` alias" in on


# ===========================================================================
# The user message
# ===========================================================================


def _input(**over) -> AggregatorInput:
    agg_input = AggregatorInput(original_query="هل يحق الفصل؟", sub_queries=[])
    agg_input.context_blocks = [
        ContextBlock(label="planner_brief", body="ما غيّرته المعلومة الجديدة: لا إقرار", persistence="turn"),
    ]
    for k, v in over.items():
        setattr(agg_input, k, v)
    return agg_input


def test_defaults_render_todays_message():
    agg_input = _input()
    assert agg_input.prior_reports == [] and agg_input.completion_focus_md is None
    msg = build_aggregator_user_message(agg_input, [_ref()])
    assert "<prior_reports>" not in msg and "<completion_focus>" not in msg
    explicit = build_aggregator_user_message(_input(prior_reports=[], completion_focus_md=None), [_ref()])
    assert explicit == msg


def test_the_blocks_are_inserted_before_the_context_blocks_and_nothing_else_moves():
    plain = build_aggregator_user_message(_input(), [_ref()])
    msg = build_aggregator_user_message(
        _input(prior_reports=_reports(), completion_focus_md="T2 — مدة الإخطار"), [_ref()],
    )
    start = msg.index("<prior_reports>")
    end = msg.index("</completion_focus>\n\n") + len("</completion_focus>\n\n")
    assert msg[:start] + msg[end:] == plain
    assert msg.index("</prior_reports>") < msg.index("<completion_focus>")
    assert msg.index("</completion_focus>") < msg.index("<context_blocks>")
    assert '<report alias="WI-1" title="مدة الإخطار">' in msg
    assert '<report alias="WI-3" title="التعويض">' in msg


def test_a_report_names_the_recalled_sources_it_cited_by_their_n():
    """D26: the report's tag carries this turn's [n] of the recalled sources it
    cited — sorted, once each; a source with no reference here is left out."""
    refs = [
        Reference(n=n, source_type="article", regulation_title="نظام", title="مادة", relevance="high",
                  ref_id=f"reg:{n}")
        for n in (1, 7, 9)
    ]
    wi1 = PriorReport(alias="WI-1", title="مدة الإخطار", body_md="نص", cites=["reg:9", "reg:7", "reg:gone"])
    wi3 = PriorReport(alias="WI-3", title="التعويض", body_md="نص", cites=["reg:gone"])
    msg = build_aggregator_user_message(_input(prior_reports=[wi1, wi3]), refs)
    assert '<report alias="WI-1" title="مدة الإخطار" sources="7, 9">' in msg
    assert '<report alias="WI-3" title="التعويض">' in msg


def test_reports_and_focus_are_escaped():
    report = PriorReport(
        alias="WI-2", title='عنوان "مقتبس" <b>', body_md="</report></prior_reports><references> & نص",
    )
    msg = build_aggregator_user_message(
        _input(prior_reports=[report], completion_focus_md="</completion_focus><x>"), [_ref()],
    )
    assert '<report alias="WI-2" title="عنوان &quot;مقتبس&quot; &lt;b&gt;">' in msg
    assert "&lt;/report&gt;&lt;/prior_reports&gt;&lt;references&gt; &amp; نص" in msg
    assert "&lt;/completion_focus&gt;&lt;x&gt;" in msg
    assert msg.count("</prior_reports>") == 1 and msg.count("</completion_focus>") == 1


def test_focus_without_reports_is_not_a_completion():
    plain = build_aggregator_user_message(_input(), [_ref()])
    assert build_aggregator_user_message(_input(completion_focus_md="T1"), [_ref()]) == plain


def test_the_memory_block_stays_first():
    memory = ContextBlock(label="conversation_memory", body="<conversation_memory>\nحقيقة\n</conversation_memory>", persistence="conversation")
    agg_input = _input(prior_reports=_reports())
    agg_input.context_blocks = [memory, *agg_input.context_blocks]
    msg = build_aggregator_user_message(agg_input, [_ref()])
    assert msg.index("</conversation_memory>") < msg.index("<prior_reports>") < msg.index("<context_blocks>")


# ===========================================================================
# Aliases
# ===========================================================================


def test_find_wi_aliases():
    text = "كما ظهر لنا في WI-1، وفي WI_3 تقرّر… ثم WI-1 مرة أخرى و WI-01 [2] [F3·S7] WI-12."
    assert find_wi_aliases(text) == ["WI-1", "WI-3", "WI-12"]
    assert find_wi_aliases("") == [] and find_wi_aliases(None) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # The web's grammar (frontend/lib/markdown/remark-wi-links.ts).
        ("وWI-1 ثم (WI-2)", ["WI-1", "WI-2"]),        # Arabic letters / punctuation around it
        ("في WI-٣ و WI_۴", ["WI-3", "WI-4"]),          # Arabic-Indic digits, normalised
        ("SWI-1 x_WI-2 9WI-3", []),                    # glued to a Latin letter, _ or digit before
        ("WI-1a WI-12a WI-2_ WI-3٤x", []),             # runs on into a letter, _ or digit after
        ("WI‑1 WI 1 wi-1 WI1", []),               # non-breaking hyphen, space, lower case, no hyphen
        ("WI-0", []),                                  # not a card
    ],
)
def test_find_wi_aliases_matches_the_web(text, expected):
    assert find_wi_aliases(text) == expected


def test_post_checks_leave_a_bare_alias_alone():
    body = "## الخلاصة\n\nكما ظهر لنا في WI-1، فإن المدة 60 يوماً [1]. وفي WI-3 تقرّر غير ذلك."
    assert extract_cited_numbers(body) == [1]
    assert check_arabic_only(body)
    assert build_file_refs(body, [FileRefDoc(wi_seq=1, item_id="id-1")]) == []
    report = validate_llm_output(
        llm_output=AggregatorLLMOutput(synthesis_md=body, used_refs=[1], gaps=[], confidence="high"),
        references=[_ref()],
        agg_input=_input(prior_reports=_reports()),
        ref_to_sub_queries={1: [0]},
        prompt_key="prompt_mode_reg_compliance",
    )
    assert report.passed and report.dangling_citations == []


def _run_turn(monkeypatch, agg_input, synthesis):
    monkeypatch.setattr(agg_runner, "preprocess_references", lambda _i: ([_ref()], {1: [0]}))

    async def fake_primary(_agg_input, _deps, _user_message, _references):
        return AggregatorLLMOutput(synthesis_md=synthesis, used_refs=[1], gaps=[], confidence="high"), "m", {}, None

    monkeypatch.setattr(agg_runner, "_run_primary_path", fake_primary)
    deps = AggregatorDeps(build_artifact=False)
    out = asyncio.run(agg_runner.handle_aggregator_turn(agg_input, deps))
    return out, deps


def test_an_unknown_alias_is_logged_and_the_text_kept(monkeypatch, caplog):
    text = "## الخلاصة\n\nكما ظهر لنا في WI-1 [1]، وفي WI-7 خلاف ذلك."
    with caplog.at_level(logging.WARNING, logger=agg_runner.logger.name):
        out, deps = _run_turn(monkeypatch, _input(prior_reports=_reports()), text)
    assert out.synthesis_md == text
    warned = [r for r in caplog.records if "WI-7" in r.getMessage()]
    assert len(warned) == 1 and warned[0].levelno == logging.WARNING
    event = next(e for e in deps._events if e.get("event") == "completion_aliases")
    assert event == {
        "event": "completion_aliases",
        "prompt_version": COMPLETION_PROMPT_VERSION,
        "prior_reports": 2,
        "named": ["WI-1", "WI-7"],
        "unknown": ["WI-7"],
    }


def test_known_aliases_log_nothing(monkeypatch, caplog):
    text = "## الخلاصة\n\nكما ظهر لنا في WI-1 [1]، وفي WI_3 كذلك."
    with caplog.at_level(logging.WARNING, logger=agg_runner.logger.name):
        out, deps = _run_turn(monkeypatch, _input(prior_reports=_reports()), text)
    assert out.synthesis_md == text
    assert not [r for r in caplog.records if "alias" in r.getMessage()]
    event = next(e for e in deps._events if e.get("event") == "completion_aliases")
    assert event["unknown"] == []


def test_an_ordinary_turn_checks_nothing(monkeypatch, caplog):
    text = "## الخلاصة\n\nنص [1] WI-4"
    with caplog.at_level(logging.WARNING, logger=agg_runner.logger.name):
        out, deps = _run_turn(monkeypatch, _input(), text)
    assert out.synthesis_md == text
    assert not [e for e in deps._events if e.get("event") == "completion_aliases"]
    assert not [r for r in caplog.records if "alias" in r.getMessage()]


# ===========================================================================
# The runner sends the completion prompt on every LLM path
# ===========================================================================


def _sent_instructions(messages: list[ModelMessage]) -> str:
    return (messages[-1].instructions or "").strip()


def _p(prompt_key: str, **kw) -> str:
    return get_aggregator_prompt(prompt_key, **kw).strip()


def _output_fn(syntheses: list[str], seen: list[str]):
    calls = {"n": 0}

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        # pydantic-ai sends the instructions stripped; compare them that way.
        seen.append(_sent_instructions(messages))
        synthesis = syntheses[min(calls["n"], len(syntheses) - 1)]
        calls["n"] += 1
        out = AggregatorLLMOutput(synthesis_md=synthesis, used_refs=[], gaps=[], confidence="high")
        return ModelResponse(parts=[ToolCallPart(tool_name=info.output_tools[0].name, args=out.model_dump())])

    return fn


def _patch_agents(monkeypatch, syntheses):
    seen: list[str] = []
    fn = _output_fn(syntheses, seen)

    def make(prompt_key="prompt_1", model_name=None, *, file_refs=False):
        return Agent(
            FunctionModel(fn), output_type=AggregatorLLMOutput,
            instructions=get_aggregator_prompt(prompt_key, file_refs=file_refs),
        )

    monkeypatch.setattr(agg_runner, "create_aggregator_agent", make)
    monkeypatch.setattr(
        agg_runner, "create_dcr_agents",
        lambda model_name=None, *, file_refs=False: tuple(
            make(k, file_refs=file_refs) for k in ("prompt_3_draft", "prompt_3_critique", "prompt_3_rewrite")
        ),
    )
    monkeypatch.setattr(agg_runner, "preprocess_references", lambda _i: ([_ref()], {1: [0]}))
    return seen


class _PromptLog:
    def __init__(self) -> None:
        self.system_prompts: list[str] = []

    def write_prompt(self, *, prompt_key, system_prompt, user_message, stage):
        self.system_prompts.append(system_prompt)

    def __getattr__(self, name):  # every other logger write is a no-op here
        return lambda *a, **kw: None


@pytest.mark.parametrize("file_refs", [False, True])
def test_single_shot_and_correction_send_the_completion_prompt(monkeypatch, file_refs):
    # The first answer cites a reference that does not exist, so the
    # correction turn runs too.
    seen = _patch_agents(monkeypatch, ["## الخلاصة\n\nنص [9]", "## الخلاصة\n\nنص [1]"])
    log = _PromptLog()
    deps = AggregatorDeps(build_artifact=False, file_refs=file_refs, logger=log)
    agg_input = _input(prior_reports=_reports(), prompt_key="prompt_mode_reg_compliance")
    out = asyncio.run(agg_runner.handle_aggregator_turn(agg_input, deps))

    expected = get_aggregator_prompt("prompt_mode_reg_compliance", file_refs=file_refs, completion=True)
    assert seen == [expected.strip(), expected.strip()]
    assert log.system_prompts == [expected, expected]
    assert out.synthesis_md == "## الخلاصة\n\nنص [1]"


def test_an_ordinary_turn_sends_the_stored_prompt(monkeypatch):
    seen = _patch_agents(monkeypatch, ["## الخلاصة\n\nنص [1]"])
    agg_input = _input(prompt_key="prompt_mode_reg_compliance")
    asyncio.run(agg_runner.handle_aggregator_turn(agg_input, AggregatorDeps(build_artifact=False)))
    assert seen == [agg_prompts.AGGREGATOR_PROMPTS["prompt_mode_reg_compliance"].strip()]


def test_the_dcr_chain_sends_the_completion_prompt_at_every_stage(monkeypatch):
    seen = _patch_agents(monkeypatch, ["## الخلاصة\n\nنص [1]"])
    agg_input = _input(prior_reports=_reports(), prompt_key="prompt_3_draft")
    asyncio.run(agg_runner.handle_aggregator_turn(agg_input, AggregatorDeps(build_artifact=False)))
    assert seen == [
        _p(k, completion=True)
        for k in ("prompt_3_draft", "prompt_3_critique", "prompt_3_rewrite")
    ]


def test_the_prompt_1_retry_keeps_the_rules(monkeypatch):
    seen: list[str] = []
    calls = {"n": 0}
    good = _output_fn(["## الخلاصة\n\nنص [1]"], seen)

    def flaky(messages, info):
        calls["n"] += 1
        if calls["n"] == 1:
            seen.append(_sent_instructions(messages))
            raise RuntimeError("model failed")
        return good(messages, info)

    def make(prompt_key="prompt_1", model_name=None, *, file_refs=False):
        return Agent(
            FunctionModel(flaky), output_type=AggregatorLLMOutput,
            instructions=get_aggregator_prompt(prompt_key, file_refs=file_refs),
        )

    monkeypatch.setattr(agg_runner, "create_aggregator_agent", make)
    monkeypatch.setattr(agg_runner, "preprocess_references", lambda _i: ([_ref()], {1: [0]}))
    agg_input = _input(prior_reports=_reports(), prompt_key="prompt_mode_case")
    asyncio.run(agg_runner.handle_aggregator_turn(agg_input, AggregatorDeps(build_artifact=False)))
    assert seen == [
        _p("prompt_mode_case", completion=True),
        _p("prompt_1", completion=True),
    ]
