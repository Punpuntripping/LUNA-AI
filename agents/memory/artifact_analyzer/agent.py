"""Agent factory. Built per call so a test or override never binds a live model."""
from __future__ import annotations

from typing import Any

from pydantic_ai import Agent, ModelRetry, RunContext, TextOutput
from pydantic_ai.usage import UsageLimits

from agents.utils.agent_models import get_agent_model
from agents.utils.structured_output import make_json_salvager
from agents.utils.today import today_line
from agents.utils.usage_limits import OUTPUT_TOKENS_CAP

from .deps import AnalyzerDeps
from .files import is_file_quote, register_file_tools
from .full_text import register_read_full_text
from .models import AnalyzerOutputLLM, output_model as output_model_for
from .prompts import system_prompt
from .tools import register_open_sources
from .verify import unread_citations, unverified_points, unverified_quotes, unverified_reading_errors

SLOT = "artifact_analyzer"

# request_limit bounds tool ROUNDS, not sources: one open_sources call takes any
# number of labels. Room for open → output, plus the salvage and quote retries.
ANALYZER_LIMITS = UsageLimits(output_tokens_limit=OUTPUT_TOKENS_CAP, request_limit=6)
# read_full_text adds a round, and its check (D10) may send the model back to read.
FULL_TEXT_LIMITS = UsageLimits(output_tokens_limit=OUTPUT_TOKENS_CAP, request_limit=8)
#: Reading a long file of the user's (find, then read a section) adds up to two rounds.
_FILE_TOOL_ROUNDS = 2

_RETRY_MSG = (
    "Reply through the output schema only (restatement, points, verdict, quotes, "
    "missing, ask_user, rationale), with no text outside it."
)
_RETRY_MSG_FULL_TEXT = (
    "Reply through the output schema only (restatement, points, verdict, quotes, "
    "missing, ask_user, rationale, reading_errors), with no text outside it."
)


def limits_for(full_text: bool, file_tools: bool = False) -> UsageLimits:
    limits = FULL_TEXT_LIMITS if full_text else ANALYZER_LIMITS
    if not file_tools:
        return limits
    return UsageLimits(
        output_tokens_limit=limits.output_tokens_limit,
        request_limit=(limits.request_limit or 0) + _FILE_TOOL_ROUNDS,
    )


def _retry_reasons(deps: AnalyzerDeps, value: AnalyzerOutputLLM) -> list[str]:
    reasons: list[str] = []
    unverified = unverified_quotes(deps, value)
    bad = [q for q in unverified if not is_file_quote(deps, q.source)]
    in_files = [q for q in unverified if is_file_quote(deps, q.source)]
    if bad:
        listed = "\n".join(f"- {q.source}: {q.text[:120]}" for q in bad)
        reasons.append(
            "These quotes are not word for word in that report or opened "
            f"source:\n{listed}\nCopy the exact text, open the source first, "
            "or remove the quote and reconsider the verdict."
        )
    if in_files:
        listed = "\n".join(f"- {q.source}: {q.text[:120]}" for q in in_files)
        reasons.append(
            "These quotes are not word for word in what you have read of the user's "
            f"files:\n{listed}\nCopy one continuous passage exactly from the file's <text> "
            "or from what a tool returned, read that part first, or remove the quote."
        )
    points = unverified_points(deps, value)
    if points:
        listed = "\n".join(f"- {p.point[:80]}: «{p.query[:120]}»" for p in points)
        reasons.append(
            "These queries are not word for word in <searched>:\n"
            f"{listed}\nCopy the query exactly from <searched>, or leave `query` empty "
            "when no query asked about that point."
        )
    errors = unverified_reading_errors(deps, value)
    if errors:
        listed = "\n".join(f"- {e.report} / {e.source}: {e.report_text[:80]}" for e in errors)
        reasons.append(
            "These reading errors are not word for word on both sides, or their "
            f"source was not read with read_full_text:\n{listed}\nCopy both texts "
            "exactly, or remove the entry."
        )
    return reasons + _unread_reasons(deps, value)


def _unread_reasons(deps: AnalyzerDeps, value: AnalyzerOutputLLM) -> list[str]:
    """D10. Checked again on the second try: a fixed answer may add such a sentence."""
    unread = unread_citations(deps, value)
    if not unread:
        return []
    listed = "\n".join(f"- {label}: «{text[:80]}»" for text, label in unread)
    return [
        "You rely on report sentences that cite a ruling or a service with a guide "
        f"you have not read in full:\n{listed}\nRead them with read_full_text and "
        "check each sentence against the full text before you answer."
    ]


def create_artifact_analyzer(
    full_text: bool = False,
    *,
    files_on: bool = False,
    files: bool = False,
    file_tools: bool = False,
) -> Agent[AnalyzerDeps, Any]:
    """``files_on``: the files flag (plan analyzer_attachments.md): its prompt and
    schema. ``files``: the turn shows <files>. ``file_tools``: one of them is not
    given whole, so find / read_sections / read_pages are offered. All off: the
    agent exactly as before."""
    output_model = output_model_for(full_text, files_on)
    agent: Agent[AnalyzerDeps, Any] = Agent(
        get_agent_model(SLOT),
        name=SLOT,
        deps_type=AnalyzerDeps,
        output_type=[
            output_model,
            TextOutput(make_json_salvager(
                output_model,
                retry_msg=_RETRY_MSG_FULL_TEXT if full_text else _RETRY_MSG,
            )),
        ],
        instructions=system_prompt(full_text, files_on=files_on, files=files, file_tools=file_tools),
        retries=2,
        output_retries=3,
    )

    @agent.instructions
    def _today() -> str:
        """Which law is in force depends on today's date."""
        return today_line()

    register_open_sources(agent)
    if full_text:
        register_read_full_text(agent)
    if files_on and files and file_tools:
        register_file_tools(agent)

    @agent.output_validator
    def _check_output(ctx: RunContext[AnalyzerDeps], value: Any) -> Any:
        """One chance to fix quotes and reading errors; after that ``finalize`` drops
        them. A second chance only to read a cited ruling (D10), when the tool is on."""
        if not isinstance(value, AnalyzerOutputLLM) or ctx.retry >= 2:
            return value
        if ctx.retry == 0:
            reasons = _retry_reasons(ctx.deps, value)
        else:
            reasons = _unread_reasons(ctx.deps, value)
        if reasons:
            raise ModelRetry("\n\n".join(reasons))
        return value

    return agent
