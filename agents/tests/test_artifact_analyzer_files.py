"""artifact_analyzer: the user's files (plan analyzer_attachments.md D2–D5).

Convo 4bbf0583: the user answered the follow-up panel with a PDF attached. The
analyzer could not read it, took its NAME («سداد دين …») as proof of payment and
answered from the old report: the file was the promissory note itself. Now, with
the files flag on, the analyzer reads the user's files (through the attachment
agent's loader, masking and checks), may quote them, a file quote never answers
a legal point, and a fact that changes the legal picture starts the search.
Flag off: everything exactly as before.
"""
from __future__ import annotations

import asyncio
import random
from typing import Any

import pytest
from pydantic_ai.messages import ModelResponse, RetryPromptPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from agents.attachment_agent.tests.fakes import (
    CONVO,
    USER,
    attachment,
    big_text,
    make_db,
    user_prompt,
)
from agents.attachment_agent.tools import find_text
from agents.memory.artifact_analyzer import agent as agent_mod, analyze, runner as runner_mod
from agents.memory.artifact_analyzer.context import load_reports, load_sources, render_turn_message
from agents.memory.artifact_analyzer.deps import AnalyzerDeps
from agents.memory.artifact_analyzer.files import (
    file_label,
    load_files,
    render_files_block,
)
from agents.memory.artifact_analyzer.models import (
    FILE_DOMAIN,
    AnalyzerCall,
    AnalyzerOutputFilesLLM,
    AnalyzerOutputFullFilesLLM,
    AnalyzerOutputFullLLM,
    AnalyzerOutputLLM,
    AnalyzerResult,
    MissingLLM,
    QuoteLLM,
    VerifiedQuote,
    output_model,
)
from agents.memory.artifact_analyzer.prompts import (
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_FULL_TEXT,
    system_prompt,
)
from agents.memory.artifact_analyzer.verify import finalize, unverified_quotes
from agents.responder.models import PriorReportArtifact, PriorReportResponse
from agents.responder.prior_report import assemble
from agents.responder.prior_report_prompt import render_prior_report_package
from agents.responder.ruling_links import quoted_rulings
from agents.tests.test_artifact_analyzer import (
    ARTICLE,
    GOOD_QUOTE,
    POINT,
    POINT_JSON,
    _reg,
    _report_row,
    _ura,
)
from backend.app.services import masking_service
from shared.files import flags as files_flags

NOTE_TITLE = "سداد دين.pdf"
NOTE = (
    "سند لأمر\n"
    "أتعهد أنا محمد سالم بأن أدفع لأمر شركة الأفق للتمويل مبلغ خمسين ألف ريال.\n"
    "رقم الهوية 1012345678\n"
    "التوقيع: محمد سالم"
)
NOTE_FACT = "أتعهد أنا محمد سالم بأن أدفع لأمر شركة الأفق للتمويل مبلغ خمسين ألف ريال."
LONG_FACT = "وقد أقر المدعى عليه باستلام المبلغ كاملًا."


@pytest.fixture(autouse=True)
def _isolated():
    """Attachments from workspace_items (the user_files switch off), no turn codec
    unless a test sets one: as the attachment agent's own tests run."""
    token = masking_service.set_active_codec(None)
    with files_flags.override(read=False, write=False):
        yield
    masking_service.reset_active_codec(token)


def _db(*files: dict) -> Any:
    """One prior report (the analyzer suite's fixture) and the given attachments."""
    db = make_db(list(files))
    db.tables["workspace_items"].append(
        _report_row("wi-1", "2026-11-02T10:00:00", user_id=USER, conversation_id=CONVO),
    )
    db.tables["retrieval_artifacts"] = [{
        "artifact_id": "wi-1", "user_id": USER, "deleted_at": None,
        "ura_json": _ura([_reg("c1"), _reg("c2")]),
    }]
    db.tables["workspace_item_references"] = [
        {"wi_id": "wi-1", "n": 5, "ref_id": "reg:c1", "domain": "regulations", "item_id": "c1", "used": True},
    ]
    db.tables["chunks_v2"] = [
        {"id": "c1", "title": "المادة 26", "summary": "ملخص المادة", "content": ARTICLE},
        {"id": "c2", "title": "المادة 21", "summary": "ملخص القديمة", "content": "نص قديم كامل"},
    ]
    return db


def _note(**over: Any) -> dict:
    return attachment("f-note", NOTE_TITLE, NOTE, wi_seq=4, doc_type="promissory_note", **over)


def _long(**over: Any) -> dict:
    return attachment("f-long", "مذكرة الدعوى", big_text(), wi_seq=5, doc_type="memo",
                      created_at="2026-11-01T11:00:00", **over)


def _call(**over: Any) -> AnalyzerCall:
    return AnalyzerCall(**{"question": "هل يغيّر هذا السند شيئًا؟", "user_id": USER,
                           "conversation_id": CONVO, **over})


def _deps(db: Any, call: AnalyzerCall, *, files_on: bool = True) -> AnalyzerDeps:
    """As the runner builds them, the files rendered (which marks a whole file read)."""
    reports = load_reports(db, call)
    sources = load_sources(db, reports)
    files = load_files(db, call) if files_on else None
    render_files_block(files)
    return AnalyzerDeps(
        supabase=db, user_id=USER, conversation_id=CONVO,
        reports={r.label: r for r in reports}, sources={s.label: s for s in sources},
        files_on=files_on, attachments=files.attachments if files else None,
    )


def _out(verdict: str, quotes: list[QuoteLLM], **over: Any) -> AnalyzerOutputFilesLLM:
    """The flag-on schema, as the model would fill it."""
    return AnalyzerOutputFilesLLM(
        restatement="سؤال", points=[POINT], verdict=verdict,
        quotes=[q.model_dump() for q in quotes], **over,
    )


FILE_QUOTE = QuoteLLM(source="F1", text=NOTE_FACT)


def _failing(deps: AnalyzerDeps, *quotes: QuoteLLM) -> list[tuple[str, str]]:
    """The quotes the check rejects, as (source, text)."""
    return [(q.source, q.text) for q in unverified_quotes(deps, _out("sufficient", list(quotes)))]


def _pair(q: QuoteLLM) -> tuple[str, str]:
    return q.source, q.text


# ── Which files ───────────────────────────────────────────────────────────────


def test_only_the_users_live_attachments_in_this_conversation_are_read() -> None:
    db = _db(
        _note(),
        attachment("f-other-user", "ملف", "نص", user_id="someone-else"),
        attachment("f-other-convo", "ملف", "نص", conversation_id="another"),
        attachment("f-deleted", "ملف", "نص", deleted_at="2026-11-03"),
        attachment("f-not-named", "ملف لم يُسمَّ", "نص"),
    )
    call = _call(file_item_ids=["f-note", "wi-1", "f-other-user", "f-other-convo", "f-deleted", "nope"])
    files = load_files(db, call)
    # A report id, another user's or conversation's file, a deleted one: not loaded.
    # A file nobody named is not loaded either.
    assert [(f.label, f.item_id) for f in files.files] == [("F1", "f-note")]


def test_nothing_named_reads_nothing() -> None:
    db = _db(_note())
    assert load_files(db, _call()) is None
    # Only a report named: nothing that is a file.
    assert load_files(db, _call(file_item_ids=["wi-1"])) is None


def test_a_new_file_named_only_as_new_is_read_and_marked() -> None:
    files = load_files(_db(_note()), _call(new_file_item_ids=["f-note"]))
    assert files.new_labels == ["F1"]
    assert "Attached to the current message: F1." in render_files_block(files)


def test_a_file_with_no_text_is_named_not_guessed() -> None:
    db = _db(attachment("f-empty", "سداد دين", ""))
    block = render_files_block(load_files(db, _call(file_item_ids=["f-empty"])))
    assert "<files_without_text>" in block and "«سداد دين»" in block
    assert "<files>" not in block


# ── How they are shown ────────────────────────────────────────────────────────


def test_a_small_file_is_given_whole_and_needs_no_tool() -> None:
    files = load_files(_db(_note()), _call(file_item_ids=["f-note"]))
    assert files.tools is False
    block = render_files_block(files)
    assert f"## F1 — «{NOTE_TITLE}» · WI-4 · promissory_note" in block
    assert f'<text file="F1">\n{NOTE}\n</text>' in block
    # No header line points at a tool that is not offered.
    assert "read_pages" not in block and "find" not in block
    (f,) = files.files
    assert f.given_whole and f.read_whole()


def test_a_long_file_comes_as_an_outline_with_the_read_tools() -> None:
    files = load_files(_db(_note(), _long()), _call(file_item_ids=["f-note", "f-long"]))
    assert files.tools is True
    block = render_files_block(files)
    assert '<text file="F1">' in block                        # the short one, whole
    assert "no outline: read it with find and read_pages" in block  # the long one
    assert LONG_FACT not in block


def test_masking_reaches_the_file_text_and_the_quote_check() -> None:
    from shared.privacy.codec import PrivacyCodec

    codec = PrivacyCodec(rng=random.Random(3))
    token = masking_service.set_active_codec(codec)
    try:
        db = _db(_note())
        call = _call(file_item_ids=["f-note"])
        deps = _deps(db, call)
        block = render_files_block(load_files(db, call))
    finally:
        masking_service.reset_active_codec(token)
    fake = codec.real_to_fake["1012345678"]
    assert "1012345678" not in block and fake in block
    # A quote is checked in the masked text the model read.
    ok = QuoteLLM(source="F1", text=f"رقم الهوية {fake}")
    real = QuoteLLM(source="F1", text="رقم الهوية 1012345678")
    assert _failing(deps, ok, real) == [_pair(real)]


# ── Quotes (D4) ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("source", ["F1", "f1", "[F1]", "F1·S2", "F01"])
def test_a_file_label_in_any_shape(source: str) -> None:
    assert file_label(source) == "F1"


@pytest.mark.parametrize("source", ["S1", "R1", "F", "", "WI-4"])
def test_not_a_file_label(source: str) -> None:
    assert file_label(source) is None


def test_a_file_quote_is_verified_and_named_as_the_users_document() -> None:
    deps = _deps(_db(_note()), _call(file_item_ids=["f-note"]))
    result = finalize(deps, _out("sufficient", [GOOD_QUOTE, FILE_QUOTE]))
    assert result.verdict == "sufficient"
    report_quote, file_quote = result.quotes
    assert file_quote.text == NOTE_FACT
    assert (file_quote.domain, file_quote.open_key, file_quote.source_name) == (FILE_DOMAIN, "f-note", NOTE_TITLE)
    assert file_quote.from_file and not report_quote.from_file
    # Not a report's words and no report behind it: no «راجع» chip, no report count.
    assert (file_quote.item_id, file_quote.report_id, file_quote.uncited) == (None, None, False)
    assert (result.files_n, result.file_quotes_n) == (1, 1)


def test_a_reworded_file_quote_is_dropped() -> None:
    deps = _deps(_db(_note()), _call(file_item_ids=["f-note"]))
    reworded = QuoteLLM(source="F1", text="تعهد محمد سالم بدفع خمسين ألف ريال لشركة الأفق")
    assert _failing(deps, reworded) == [_pair(reworded)]
    result = finalize(deps, _out("sufficient", [GOOD_QUOTE, reworded]))
    assert result.quotes_dropped == 1 and result.file_quotes_n == 0


def test_a_mislabelled_file_quote_still_counts() -> None:
    deps = _deps(_db(_note(), _long()), _call(file_item_ids=["f-note", "f-long"]))
    (quote,) = finalize(deps, _out("partial", [QuoteLLM(source="F2", text=NOTE_FACT), GOOD_QUOTE])).quotes[:1]
    assert quote.open_key == "f-note"


def test_a_long_file_is_quotable_only_after_it_is_read() -> None:
    deps = _deps(_db(_long()), _call(file_item_ids=["f-long"]))
    quote = QuoteLLM(source="F1", text=LONG_FACT)
    assert _failing(deps, quote) == [_pair(quote)]
    find_text(deps.attachments, "أقر المدعى عليه")
    assert _failing(deps, quote) == []


def test_without_the_flag_a_file_label_is_an_unknown_source() -> None:
    deps = _deps(_db(_note()), _call(file_item_ids=["f-note"]), files_on=False)
    assert _failing(deps, FILE_QUOTE) == [_pair(FILE_QUOTE)]


@pytest.mark.parametrize(
    ("verdict", "with_report_quote", "expected"),
    [
        # A file states a fact; it never answers the legal point on its own.
        ("sufficient", False, "insufficient"),
        ("partial", False, "insufficient"),
        ("sufficient", True, "sufficient"),
        ("partial", True, "partial"),
    ],
)
def test_file_quotes_alone_never_carry_a_verdict(verdict, with_report_quote, expected) -> None:
    deps = _deps(_db(_note()), _call(file_item_ids=["f-note"]))
    quotes = [FILE_QUOTE] + ([GOOD_QUOTE] if with_report_quote else [])
    missing = [MissingLLM(text="مدة التقادم")] if verdict == "partial" else []
    assert finalize(deps, _out(verdict, quotes, missing=missing)).verdict == expected


def test_a_low_confidence_report_is_not_rescued_by_a_file_quote() -> None:
    deps = _deps(_db(_note()), _call(file_item_ids=["f-note"]))
    deps.reports["R1"].confidence = "low"
    assert finalize(deps, _out("sufficient", [GOOD_QUOTE, FILE_QUOTE])).verdict == "partial"


# ── A fact that changes the picture (D5) ──────────────────────────────────────


def test_flag_on_a_changed_picture_starts_the_search() -> None:
    deps = _deps(_db(_note()), _call(file_item_ids=["f-note"]))
    result = finalize(deps, _out("sufficient", [GOOD_QUOTE, FILE_QUOTE], changes_governing_law=True))
    assert (result.verdict, result.picture_changed) == ("insufficient", True)
    # The search gets a target even when the model listed none.
    assert result.missing and "تغيّر بها" in result.missing[0]
    # The report's words were written for the other picture: only the user's fact
    # is handed on as established, named as their document.
    handoff = result.handoff()
    assert [(q.text, q.source_name) for q in handoff.covered_quotes] == [
        (NOTE_FACT, f"مستند المستخدم «{NOTE_TITLE}»"),
    ]


def test_flag_on_a_changed_picture_keeps_what_the_model_said_is_missing() -> None:
    deps = _deps(_db(_note()), _call(file_item_ids=["f-note"]))
    out = _out("partial", [GOOD_QUOTE], changes_governing_law=True,
               missing=[MissingLLM(text="حجية السند لأمر في التنفيذ")])
    result = finalize(deps, out)
    assert (result.verdict, result.missing) == ("insufficient", ["حجية السند لأمر في التنفيذ"])


def test_flag_on_a_changed_picture_says_what_changed_beside_an_unsearched_point() -> None:
    deps = _deps(_db(_note()), _call(file_item_ids=["f-note"]))
    out = _out("sufficient", [GOOD_QUOTE], changes_governing_law=True)
    out.points.append(POINT.model_copy(update={"point": "حجية السند لأمر", "query": ""}))
    result = finalize(deps, out)
    assert result.verdict == "insufficient"
    assert "تغيّر بها" in result.missing[0] and result.missing[1:] == ["حجية السند لأمر"]


def test_flag_on_without_files_the_rule_still_holds() -> None:
    deps = _deps(_db(), _call())
    result = finalize(deps, _out("sufficient", [GOOD_QUOTE], changes_governing_law=True))
    assert result.verdict == "insufficient"


def test_flag_off_the_old_rule_partial() -> None:
    deps = _deps(_db(), _call(), files_on=False)
    out = AnalyzerOutputLLM(restatement="س", points=[POINT], verdict="sufficient",
                            quotes=[GOOD_QUOTE], changes_governing_law=True)
    result = finalize(deps, out)
    assert (result.verdict, result.picture_changed) == ("partial", False)
    assert "النظام المنطبق" in result.missing[0]
    # And the handoff is as before: every quote, its own source name.
    assert [q.text for q in result.handoff().covered_quotes] == [result.quotes[0].text]


# ── Prompt and schema ─────────────────────────────────────────────────────────


def test_flag_off_prompt_and_schema_are_the_old_ones() -> None:
    assert system_prompt(False) is SYSTEM_PROMPT
    assert system_prompt(True) is SYSTEM_PROMPT_FULL_TEXT
    # files / tools without the flag change nothing.
    assert system_prompt(False, files=True, file_tools=True) is SYSTEM_PROMPT
    assert output_model(False) is AnalyzerOutputLLM and output_model(True) is AnalyzerOutputFullLLM


def test_flag_on_schema_keeps_every_field_name_and_order() -> None:
    assert output_model(False, True) is AnalyzerOutputFilesLLM
    assert output_model(True, True) is AnalyzerOutputFullFilesLLM
    assert list(AnalyzerOutputFilesLLM.model_fields) == list(AnalyzerOutputLLM.model_fields)
    assert list(AnalyzerOutputFullFilesLLM.model_fields) == list(AnalyzerOutputFullLLM.model_fields)
    described = AnalyzerOutputFilesLLM.model_fields["changes_governing_law"].description
    for part in ("the kind of party", "the kind of instrument or claim", "the stage of the dispute"):
        assert part in described
    assert issubclass(AnalyzerOutputFullFilesLLM, AnalyzerOutputFullLLM)


def test_flag_on_prompt_widens_step_5_and_explains_the_panel_labels() -> None:
    on = system_prompt(False, files_on=True)
    for text in (on, system_prompt(True, files_on=True)):
        assert "«السؤال من ريحان: …»" in text and "«الجواب من المستخدم: …»" in text
        assert "«س: …»" in text and "«ج: …»" in text
        assert "A file's name is not its content" in text
        assert "the kind of instrument or claim" in text
        assert "Do not call that sufficient." not in text
        assert "The verdict is then `insufficient`" in text
    # No <files>: neither the files section nor the tools.
    assert "## The user's files" not in on and "read_sections" not in on
    assert "السؤال من ريحان" not in SYSTEM_PROMPT


def test_flag_on_prompt_with_files_names_the_tools_only_when_offered() -> None:
    whole = system_prompt(False, files_on=True, files=True)
    tools = system_prompt(False, files_on=True, files=True, file_tools=True)
    for text in (whole, tools):
        assert "## The user's files" in text and "a file label (F1)" in text
        assert "never by its name" in text
    assert "read_sections" not in whole and "`find`" not in whole
    assert "`read_sections`" in tools and "`F1·S7` is section 7 of file F1" in tools
    # The full-text variant keeps its own section and gains the files one.
    full = system_prompt(True, files_on=True, files=True, file_tools=True)
    assert "## Reading in full" in full and "## The user's files" in full


# ── End to end, with a scripted model ─────────────────────────────────────────


def _script(steps: list, seen: dict) -> FunctionModel:
    it = iter(steps)

    def respond(messages: list, info: Any) -> ModelResponse:
        seen.setdefault("tools", {t.name for t in info.function_tools})
        seen.setdefault("instructions", info.instructions)
        seen.setdefault("schema", info.output_tools[0].parameters_json_schema)
        seen.setdefault("prompt", user_prompt(messages))
        seen.setdefault("returns", []).extend(
            str(p.content) for m in messages for p in m.parts if isinstance(p, ToolReturnPart)
        )
        seen.setdefault("retries", []).extend(
            str(p.content) for m in messages for p in m.parts if isinstance(p, RetryPromptPart)
        )
        step = next(it)
        if isinstance(step, dict):
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, step)])
        return ModelResponse(parts=[step])

    return FunctionModel(respond)


def _final(verdict: str, quotes: list[dict], **over: Any) -> dict:
    return {"restatement": "س", "points": [POINT_JSON], "verdict": verdict, "quotes": quotes,
            "missing": [], **over}


def _run(monkeypatch, steps: list, call: AnalyzerCall, db: Any, *, on: bool) -> tuple[AnalyzerResult, dict]:
    seen: dict = {}
    monkeypatch.setattr(runner_mod, "files_enabled", lambda _user: on)
    monkeypatch.setattr(runner_mod, "full_text_enabled", lambda _user: False)
    monkeypatch.setattr(agent_mod, "get_agent_model", lambda _slot: _script(steps, seen))
    return asyncio.run(analyze(call, db)), seen


REPORT_QUOTE_JSON = {"source": "R1", "text": GOOD_QUOTE.text}


def test_flag_off_the_run_is_byte_identical_whatever_ids_are_passed(monkeypatch) -> None:
    db = _db(_note(), _long())
    step = [_final("sufficient", [REPORT_QUOTE_JSON])]
    with_ids, seen_ids = _run(monkeypatch, step, _call(file_item_ids=["f-note", "f-long"],
                                                       new_file_item_ids=["f-note"]), db, on=False)
    plain, seen_plain = _run(monkeypatch, step, _call(), db, on=False)
    for key in ("tools", "instructions", "schema", "prompt"):
        assert seen_ids[key] == seen_plain[key], key
    assert seen_plain["tools"] == {"open_sources"}
    assert SYSTEM_PROMPT in seen_plain["instructions"]
    assert "<files>" not in seen_ids["prompt"]
    assert (with_ids.verdict, with_ids.files_n) == (plain.verdict, 0)
    # The files were never even read.
    assert not db.ops("attachment_segment_maps", "attachment_pages")


def test_flag_on_without_files_the_message_is_unchanged(monkeypatch) -> None:
    db = _db()
    _, on = _run(monkeypatch, [_final("sufficient", [REPORT_QUOTE_JSON])], _call(), db, on=True)
    _, off = _run(monkeypatch, [_final("sufficient", [REPORT_QUOTE_JSON])], _call(), db, on=False)
    assert on["prompt"] == off["prompt"]
    assert on["tools"] == {"open_sources"}
    assert "السؤال من ريحان" in on["instructions"] and "## The user's files" not in on["instructions"]


def test_the_promissory_note_is_read_and_changes_the_picture(monkeypatch) -> None:
    """4bbf0583 as it should go: the file is read whole, its fact quoted, and the
    analyzer sends the turn to a search instead of answering from the old report."""
    call = _call(file_item_ids=["f-note"], new_file_item_ids=["f-note"])
    result, seen = _run(monkeypatch, [
        _final("partial", [REPORT_QUOTE_JSON, {"source": "F1", "text": NOTE_FACT}],
               changes_governing_law=True),
    ], call, _db(_note()), on=True)
    assert NOTE in seen["prompt"] and "Attached to the current message: F1." in seen["prompt"]
    assert seen["prompt"].index("<files>") < seen["prompt"].index("<report ")
    assert seen["tools"] == {"open_sources"}  # small file: no read tool
    assert "## The user's files" in seen["instructions"]
    assert "kind of instrument or claim" in str(seen["schema"])
    assert (result.verdict, result.picture_changed, result.file_quotes_n) == ("insufficient", True, 1)
    assert [q.source_name for q in result.handoff().covered_quotes] == [f"مستند المستخدم «{NOTE_TITLE}»"]


def test_a_long_file_is_searched_then_quoted(monkeypatch) -> None:
    result, seen = _run(monkeypatch, [
        ToolCallPart("find", {"phrase": "أقر المدعى عليه"}),
        _final("sufficient", [REPORT_QUOTE_JSON, {"source": "F1", "text": LONG_FACT}]),
    ], _call(file_item_ids=["f-long"]), _db(_long()), on=True)
    assert {"find", "read_sections", "read_pages"} <= seen["tools"]
    assert LONG_FACT in seen["returns"][0]
    assert (result.verdict, result.file_quotes_n) == ("sufficient", 1)


def test_an_unread_file_quote_gets_one_chance_to_be_fixed(monkeypatch) -> None:
    result, seen = _run(monkeypatch, [
        _final("sufficient", [REPORT_QUOTE_JSON, {"source": "F1", "text": LONG_FACT}]),
        ToolCallPart("read_pages", {"file": "F1", "from_page": 1, "to_page": 9}),
        _final("sufficient", [REPORT_QUOTE_JSON, {"source": "F1", "text": LONG_FACT}]),
    ], _call(file_item_ids=["f-long"]), _db(_long()), on=True)
    assert any("what you have read of the user's files" in r for r in seen["retries"])
    assert result.file_quotes_n == 1 and result.quotes_dropped == 0


def test_a_failed_file_read_falls_back_to_the_search(monkeypatch) -> None:
    db = _db(_note())
    db.fail.add(("workspace_items", "select"))
    result, _ = _run(monkeypatch, [], _call(file_item_ids=["f-note"]), db, on=True)
    assert (result.verdict, result.degraded) == ("insufficient", True)


def test_turn_message_without_files_is_the_old_one() -> None:
    db = _db()
    reports = load_reports(db, _call())
    sources = load_sources(db, reports)
    assert render_turn_message(_call(), reports, sources, "") == render_turn_message(_call(), reports, sources)


# ── The reply ─────────────────────────────────────────────────────────────────


def _file_vq() -> VerifiedQuote:
    return VerifiedQuote(text=NOTE_FACT, source_name=NOTE_TITLE, domain=FILE_DOMAIN, open_key="f-note")


def _report_vq() -> VerifiedQuote:
    return VerifiedQuote(text="نص التقرير", source_name="نظام التنفيذ — المادة 26", item_id="wi-1",
                         report_title="حجز الراتب", report_id="wi-1")


def test_the_reply_names_a_file_quote_as_the_users_document() -> None:
    result = AnalyzerResult(verdict="sufficient", restatement="س", quotes=[_report_vq(), _file_vq()])
    reply = assemble(result, PriorReportResponse(chat_summary_md="بحسب مستندك أنت مدين للشركة.[2] والحكم كذا.[1]"))
    refs = next(e for e in reply.sse_events if e["type"] == "reply_metadata")["metadata"]["quote_refs"]
    by_text = {r["text"]: r for r in refs}
    assert by_text[NOTE_FACT]["source"] == f"من مستندك «{NOTE_TITLE}»"
    assert "note" not in by_text[NOTE_FACT]  # never «وجدنا مصدرًا متعلقًا بسؤالك»
    # The «راجع» chip still points at the report, never at the file.
    chip = next(e for e in reply.sse_events if e["type"] == "referenced_existing_item")
    assert chip["item_id"] == "wi-1"


def test_the_fallback_reply_prints_the_file_quote_as_the_users_document() -> None:
    result = AnalyzerResult(verdict="sufficient", restatement="س", quotes=[_report_vq(), _file_vq()])
    reply = assemble(result, None)
    assert f"> «{NOTE_FACT}»\n— من مستندك «{NOTE_TITLE}»" in reply.chat_summary


def test_the_responder_is_told_a_file_passage_is_the_users_own() -> None:
    with_file = render_prior_report_package(PriorReportArtifact(
        question="س", verdict="sufficient", quotes=[_report_vq(), _file_vq()],
    ))
    assert 'kind="user_file"' in with_file and f"مستند المستخدم «{NOTE_TITLE}»" in with_file
    assert "## The user's own documents" in with_file
    without = render_prior_report_package(PriorReportArtifact(
        question="س", verdict="sufficient", quotes=[_report_vq()],
    ))
    assert "user_file" not in without and "own documents" not in without


def test_a_file_quote_never_gets_a_library_link() -> None:
    result = AnalyzerResult(verdict="sufficient", quotes=[_file_vq()])
    assert quoted_rulings(result) == []
