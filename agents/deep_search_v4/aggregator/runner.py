"""Runner — orchestrates the full aggregator turn.

handle_aggregator_turn pipeline:

    preprocess → LLM (primary) → postvalidate
              ↓ on hard-gate failure (citation_ok / gap_honesty_ok)
              LLM (self-correction with message_history) → postvalidate
              ↓
           strip <thinking> → build artifact → log → return

Self-correction (2026-06) — when the primary output fails one of the two hard
post-validator gates, the runner re-invokes the SAME agent (same prompt mode,
same model) with the prior message history threaded through, plus a targeted
Arabic instruction listing only the gate-specific violations. The model patches
its own previous output surgically instead of regenerating on a different
prompt/model. Capped at one corrective turn; if the corrected output still
fails, ships primary with ``validation.passed=False`` for observability.

For prompt_3 (Draft-Critique-Rewrite), the primary path runs three LLM calls
sequentially on the primary model. Self-correction is SKIPPED for DCR (the
DCR chain has its own exception fallback at ``_run_primary_path``).

Exception fallback (2026-08) — when the single-shot LLM call *raises* (as
opposed to producing output that fails a gate), the runner takes one bounded
retry on ``prompt_1`` before degrading to the placeholder. Without it a single
``UnexpectedModelBehavior`` threw away a fully-paid-for retrieval and shipped
the user an apology. See ``_run_single_shot``.
"""
from __future__ import annotations

import contextlib
import logging
import re
import time
from typing import Any

from pydantic_ai import capture_run_messages
from pydantic_ai.usage import RunUsage

from agents.utils.agent_models import (
    fired_model,
    plan_agent_retry,
    record_failed_run,
    slot_on_chain_v2,
)
from shared.library.supersession import responder_line

from .agent import create_aggregator_agent, create_dcr_agents
from .artifact_builder import build_artifact, render_reference_block
from .correction import build_correction_prompt, failing_gate_names
from .deps import AggregatorDeps
from .file_refs import build_file_refs
from .models import (
    AggregatorInput,
    AggregatorLLMOutput,
    AggregatorOutput,
    Reference,
    ValidationReport,
)
from .postvalidator import (
    extract_cited_numbers,
    strip_thinking_block,
    validate_llm_output,
)
from .preprocessor import (
    attach_source_views,
    collect_ordered_ura_results,
    collect_transitions,
    preprocess_references,
)
from .prompts import (
    COMPLETION_PROMPT_VERSION,
    build_aggregator_user_message,
    get_aggregator_prompt,
)

logger = logging.getLogger(__name__)

# A card alias in the answer — the same grammar the web links
# (frontend/lib/markdown/remark-wi-links.ts), so the log and the links agree:
# ``WI`` upper case, an ASCII ``-`` or ``_`` (the non-breaking hyphen is not
# one), then the number in Latin or Arabic-Indic digits; never glued to a Latin
# letter, digit or ``_`` («SWI-1», «WI-1a»). Arabic letters around it are fine.
_WI_ALIAS_RE = re.compile(
    r"(?<![A-Za-z0-9_])WI[-_]([0-9٠-٩۰-۹]+)"
    r"(?![A-Za-z0-9_٠-٩۰-۹])"
)


def find_wi_aliases(text: str | None) -> list[str]:
    """The card aliases in ``text`` as ``WI-<n>`` (Latin digits), distinct, in
    order of first mention. ``WI-0`` is not a card and is skipped."""
    seqs = (int(m.group(1)) for m in _WI_ALIAS_RE.finditer(text or ""))
    return list(dict.fromkeys(f"WI-{n}" for n in seqs if n > 0))


def _is_completion(agg_input: Any) -> bool:
    """A «البحث التكميلي» turn: it completes earlier reports (supplementary_search.md §8)."""
    return bool(getattr(agg_input, "prior_reports", None))


# User-facing gap text for a hard aggregator failure. MUST stay Arabic and free
# of internal identifiers: ``gaps`` is injected verbatim into the
# planner-responder prompt (planner/prompts.py — "### Reported gaps"), which is
# instructed to state gaps explicitly, so anything placed here can be read out
# to the user. Putting ``exc.__class__.__name__`` here once produced an answer
# telling a lawyer the search hit «خللاً فنياً (UnexpectedModelBehavior)». The
# exception detail belongs in ``raw_logs``, which no prompt ever sees.
_MODEL_FAILURE_GAP_AR = "تعذّر تجميع نتائج البحث تقنياً — لم تكتمل الإجابة"


def _accrue_agg_usage(deps: Any, result: Any) -> None:
    """Append one aggregator LLM call's usage to ``deps._usage_entries``.
    Best-effort; the aggregator's many call paths each call this so the final
    ledger row sums them all.

    Captures the ACTUALLY-FIRED model from the result (last ModelResponse's
    model_name) — NOT ``deps.primary_model``, which is a vestigial provenance
    label ("qwen3.6-plus") that does not select the model. The real model is the
    ``aggregator`` tier FallbackModel (``AGENT_MODELS['aggregator']`` →
    deepseek-v4-flash, or its fallback). usage_by_model prices off this.
    """
    try:
        u = result.usage()
        model = None
        try:
            for m in (result.all_messages() or []):
                mn = getattr(m, "model_name", None)
                if mn:
                    model = mn
        except Exception:
            pass
        deps._usage_entries.append({
            "agent": "aggregator",
            "model": model,  # actual fired model; None → usage_by_model uses the slot default
            "input_tokens": int(getattr(u, "input_tokens", 0) or 0),
            "output_tokens": int(getattr(u, "output_tokens", 0) or 0),
            "cached_tokens": int(getattr(u, "cache_read_tokens", 0) or 0),
            "details": {"reasoning_tokens": int((getattr(u, "details", None) or {}).get("reasoning_tokens", 0) or 0)},
        })
    except Exception:
        pass


def _emit_aggregator_ledger(deps: Any, model_used: str | None = None) -> None:
    """Emit ``deep_search.aggregator`` ledger rows summing every LLM call this
    turn made (single-shot / correction / DCR draft+critique+rewrite), priced per
    ACTUAL fired model via usage_by_model. ``model_used`` (the vestigial
    provenance label) is intentionally ignored. Runs inside the dispatch capture
    scope; no-op outside it. Never raises."""
    try:
        from agents.utils.usage_sink import record_call
        from agents.utils.agent_models import usage_by_model
        ents = deps._usage_entries or []
        if not ents:
            return
        for model, toks in usage_by_model(ents).items():
            ti = int(toks.get("input", 0) or 0)
            to = int(toks.get("output", 0) or 0)
            if not ti and not to:
                continue
            record_call(
                agent="deep_search.aggregator",
                model=model,
                agent_family="deep_search",
                tokens_in=ti,
                tokens_out=to,
                tokens_reasoning=int(toks.get("reasoning", 0) or 0),
                tokens_cached=int(toks.get("cached", 0) or 0),
            )
    except Exception:
        logger.debug("aggregator ledger emit failed", exc_info=True)


async def handle_aggregator_turn(
    agg_input: AggregatorInput,
    deps: AggregatorDeps,
) -> AggregatorOutput:
    """Run the full aggregator pipeline end to end.

    Args:
        agg_input: Reranker results + original query + domain/session metadata.
        deps: Model selection + logger + artifact toggle.

    Returns:
        AggregatorOutput with synthesis_md, references, validation, and
        (optionally) a frontend artifact.
    """
    t0 = time.perf_counter()
    completion = _is_completion(agg_input)

    # 1. Preprocess — assign citation numbers in code (NOT in LLM).
    references, ref_to_sub_queries = preprocess_references(agg_input)
    _emit(deps, {"event": "preprocess_done", "ref_count": len(references)})

    if not references:
        logger.warning(
            "aggregator: no references after preprocessing — returning empty synthesis"
        )
        return _empty_output(agg_input, deps, duration_s=time.perf_counter() - t0)

    # 1b. Stage-3 source-view resolution (parallel Supabase lookups). Pure
    # additive UX metadata -- failures are swallowed in attach_source_views and
    # the pipeline proceeds with source_view=None for the affected refs.
    if deps.supabase is not None and agg_input.ura is not None:
        ura_results = collect_ordered_ura_results(agg_input.ura)
        try:
            await attach_source_views(deps.supabase, references, ura_results)
            _emit(
                deps,
                {
                    "event": "source_views_attached",
                    "count": sum(1 for r in references if r.source_view is not None),
                },
            )
        except Exception as exc:  # noqa: BLE001
            # Defense in depth -- attach_source_views already catches per-ref
            # failures. This guards against gather/loop-level errors.
            logger.warning("aggregator: attach_source_views failed: %s", exc)

    user_message = build_aggregator_user_message(agg_input, references)

    # 2. Primary path — per-prompt routing. ``primary_result`` is the
    # AgentRunResult from the single-shot path (carries message_history for
    # self-correction); None for DCR / DCR-exception-fallback paths.
    llm_output, model_used, raw_logs, primary_result = await _run_primary_path(
        agg_input, deps, user_message, references
    )

    # 3. Validate primary output.
    primary_final_refs = _compute_final_references(llm_output, references)
    validation = _validate(llm_output, references, agg_input, ref_to_sub_queries,
                           agg_input.prompt_key,
                           final_references=primary_final_refs)

    # 4. Self-correct on hard-gate failure (one bounded turn).
    #
    # Hard gates after 2026-06: ``citation_ok`` (no dangling [N]) AND
    # ``gap_honesty_ok`` (insufficient sub-queries surfaced in gaps[]).
    # ``arabic_only_ok`` and ``structure_ok`` ride along in
    # ``validation.notes`` but never trigger correction.
    #
    # Correction uses the SAME prompt mode + SAME model + the prior
    # message history so the model patches its own output surgically.
    # If the corrected output still fails, we ship it with
    # ``validation.passed=False`` for observability (no infinite loop).
    if not validation.passed and primary_result is not None:
        correction_msg = build_correction_prompt(
            validation, agg_input, llm_output, references,
        )
        if correction_msg is not None:
            _emit(deps, {
                "event": "correction_triggered",
                "failing_gates": failing_gate_names(validation),
                "notes": validation.notes,
            })
            try:
                corrected_output, corrected_raw = await _run_correction(
                    deps,
                    model_name=model_used,
                    prompt_key=agg_input.prompt_key,
                    prior_messages=primary_result.new_messages(),
                    correction_msg=correction_msg,
                    completion=completion,
                )
                # Preserve primary raw output under a distinct prefix so the
                # log diff between primary and corrected output is auditable.
                primary_logs = {f"primary_{k}": v for k, v in raw_logs.items()}
                raw_logs = {
                    **primary_logs,
                    "correction": corrected_raw,
                    "correction_notes": "\n".join(validation.notes),
                }
                llm_output = corrected_output
                corrected_final_refs = _compute_final_references(
                    llm_output, references,
                )
                validation = _validate(
                    llm_output, references, agg_input, ref_to_sub_queries,
                    agg_input.prompt_key,  # KEEP planner-chosen mode
                    final_references=corrected_final_refs,
                )
                _emit(deps, {
                    "event": "correction_done",
                    "passed": validation.passed,
                })
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "aggregator: self-correction failed (%s) — shipping primary",
                    exc,
                )
                _emit(deps, {
                    "event": "correction_failed",
                    "error": str(exc),
                })
                # validation stays the failing report; raw_logs unchanged.

    # 5. Strip thinking, assemble output, build artifact.
    clean_synthesis = strip_thinking_block(llm_output.synthesis_md).strip()
    thinking_block = _extract_thinking(llm_output.synthesis_md)

    if completion:
        _check_wi_aliases(clean_synthesis, agg_input, deps)

    # ``final_prompt_key`` always reflects the planner's chosen mode now.
    # Pre-2026-06 this collapsed to ``prompt_1`` on validation failure
    # because the fallback always ran on CRAC; self-correction preserves
    # the original mode so the metadata stays accurate.
    final_prompt_key = agg_input.prompt_key

    # H1 — filter references[] to those the LLM actually cited.
    # Aggregator picks (used_refs); runner enforces. Take the union of
    # LLM-declared used_refs and regex-extracted cited numbers so a
    # malformed used_refs[] can't accidentally erase the panel.
    final_references = _compute_final_references(llm_output, references)

    artifact = None
    if deps.build_artifact:
        artifact = build_artifact(
            agg_input=agg_input,
            synthesis_md=clean_synthesis,
            references=final_references,
            confidence=llm_output.confidence,
            disclaimer_ar=deps.disclaimer_ar,
            prompt_key=final_prompt_key,
            model_used=model_used,
        )

    # L4 — programmatic gap enumeration. Append a gap entry for every
    # insufficient sub-query the LLM didn't already flag, so coverage
    # holes can't disappear from the output even when the model is
    # over-confident.
    final_gaps = _enrich_gaps(llm_output.gaps or [], agg_input)

    # File refs (aggregator_file_refs.md §4.4): read the [F1·S7] / [F1] tags the
    # aggregator wrote and resolve them against the documents it was shown. Code
    # never edits the text: an unresolved tag stays in it and simply gets no row.
    file_refs = (
        build_file_refs(clean_synthesis, agg_input.file_ref_docs)
        if agg_input.file_ref_docs
        else []
    )
    if agg_input.file_ref_docs:
        _emit(deps, {"event": "file_refs_built", "count": len(file_refs)})

    output = AggregatorOutput(
        synthesis_md=clean_synthesis,
        references=final_references,
        confidence=llm_output.confidence,
        gaps=final_gaps,
        disclaimer_ar=deps.disclaimer_ar,
        prompt_key=final_prompt_key,
        model_used=model_used,
        validation=validation,
        artifact=artifact,
        # Migration 049: pass the preprocessor's mapping out so the publisher
        # can populate workspace_item_references.sub_queries[]. Filter to refs
        # that survived the citation post-filter so the persisted state
        # matches the panel the user actually sees.
        ref_to_sub_queries={
            r.n: list(ref_to_sub_queries.get(r.n, [])) for r in final_references
        },
        transition_line=_transition_line(agg_input, llm_output, clean_synthesis),
        file_refs=file_refs,
    )

    duration_s = time.perf_counter() - t0

    # 5. Log if logger attached.
    if deps.logger is not None:
        try:
            deps.logger.write_synthesis(clean_synthesis,
                                         render_reference_block(final_references))
            deps.logger.write_references(final_references)
            deps.logger.write_validation(validation, final_prompt_key, model_used)
            if thinking_block:
                deps.logger.write_thinking(thinking_block)
            for stage, raw_text in raw_logs.items():
                deps.logger.write_llm_raw(stage, raw_text)
            deps.logger.write_run_summary(agg_input, output, duration_s)
        except Exception as exc:  # noqa: BLE001
            logger.warning("aggregator: logger failed: %s", exc)

    _emit(deps, {
        "event": "aggregator_done",
        "duration_s": duration_s,
        "passed": validation.passed,
        "model": model_used,
        "ref_count": len(final_references),
        "ref_count_pre_filter": len(references),
        "cited": len(validation.cited_numbers),
    })

    # One deep_search.aggregator ledger row summing every LLM call above.
    _emit_aggregator_ledger(deps, model_used)

    return output


# ---------------------------------------------------------------------------
# Primary path routing — single-shot vs DCR chain
# ---------------------------------------------------------------------------


async def _run_primary_path(
    agg_input: AggregatorInput,
    deps: AggregatorDeps,
    user_message: str,
    references: list[Reference],
) -> tuple[AggregatorLLMOutput, str, dict[str, str], Any]:
    """Dispatch to single-shot or DCR based on prompt_key / enable_dcr.

    Returns ``(llm_output, model_used, raw_logs, primary_result)``.

    ``primary_result`` is the Pydantic AI ``AgentRunResult`` from the
    single-shot run when self-correction is allowed; ``None`` for DCR paths
    (DCR has its own internal exception fallback and self-correction is
    skipped for it), for DCR's exception-fallback path (same reason), and on
    LLM exceptions in the single-shot path — where the bounded prompt_1 retry
    (``allow_fallback``) either recovers with history that no longer matches
    the planner's mode, or every attempt raised and there is no history at all.
    """
    use_dcr = (
        agg_input.enable_dcr
        or agg_input.prompt_key.startswith("prompt_3")
    )
    completion = _is_completion(agg_input)

    if use_dcr:
        try:
            output, model, raw = await _run_dcr_chain(
                agg_input, deps, user_message, references, completion=completion,
            )
            return output, model, raw, None  # DCR skips self-correction
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "aggregator: DCR chain failed (%s) — falling back to single-shot %s",
                exc, deps.fallback_model,
            )
            output, model, raw, _ = await _run_single_shot(
                agg_input, deps, user_message,
                stage_key="dcr_fallback",
                model_name=deps.fallback_model,
                prompt_key="prompt_1",
                completion=completion,
            )
            # DCR exception-fallback also skips self-correction — already a
            # mode-collapse path, layering correction on top adds complexity
            # without clear benefit.
            return output, model, raw, None

    return await _run_single_shot(
        agg_input, deps, user_message,
        stage_key="single",
        model_name=deps.primary_model,
        prompt_key=agg_input.prompt_key,
        allow_fallback=True,
        completion=completion,
    )


def _completion_instructions(
    agent: Any, prompt_key: str, deps: AggregatorDeps, completion: bool,
) -> Any:
    """Around one run: the agent's prompt plus the completion rules.

    The factories build an agent's instructions from ``prompt_key`` and the
    file-tag switch only. A completion turn needs that same prompt with
    :func:`~.prompts.with_completion` applied, so it is swapped in for the run
    (``Agent.override`` scopes it to the current task). Off — every ordinary
    search — the agent runs exactly as built.
    """
    if not completion:
        return contextlib.nullcontext()
    return agent.override(
        instructions=get_aggregator_prompt(
            prompt_key, file_refs=deps.file_refs, completion=True,
        ),
    )


async def _attempt_single_shot(
    deps: AggregatorDeps,
    user_message: str,
    stage_key: str,
    model_name: str,
    prompt_key: str,
    *,
    completion: bool = False,
    model: Any = None,
    messages: list | None = None,
) -> tuple[AggregatorLLMOutput, str, str, Any]:
    """One LLM attempt. Raises on failure — the caller decides how to degrade.

    Returns ``(llm_output, model_name, raw_text, agent_run_result)``.

    ``model``: run on this chain instead of the agent's own (a retry that
    starts after the provider that failed, LLM_CHAIN_V2). ``messages``: filled
    with the run's messages, also when it raises, so the caller can tell which
    provider the failed attempt ended on. Under LLM_CHAIN_V2 the returned
    model name is the registry key of the cell that answered, not the label.
    """
    agent = create_aggregator_agent(
        prompt_key=prompt_key, model_name=model_name, file_refs=deps.file_refs,
    )
    _log_prompt(deps, prompt_key, user_message, stage_key, completion=completion)
    run_kwargs = {"model": model} if model is not None else {}
    spent = RunUsage()
    with _completion_instructions(agent, prompt_key, deps, completion), \
            capture_run_messages() as captured:
        try:
            result = await agent.run(user_message, usage=spent, **run_kwargs)
        except Exception:
            # LLM_CHAIN_V2: the finished requests of a failed attempt, at $0.
            record_failed_run("deep_search.aggregator", "aggregator", spent, captured)
            raise
        finally:
            if messages is not None:
                messages.extend(captured)
    _accrue_agg_usage(deps, result)
    if slot_on_chain_v2("aggregator"):
        model_name = fired_model(result.all_messages()) or model_name
    return result.output, model_name, _stringify_result(result), result


async def _run_single_shot(
    agg_input: AggregatorInput,
    deps: AggregatorDeps,
    user_message: str,
    stage_key: str,
    model_name: str,
    prompt_key: str,
    allow_fallback: bool = False,
    completion: bool = False,
) -> tuple[AggregatorLLMOutput, str, dict[str, str], Any]:
    """Run one LLM call with the given model + prompt.

    Returns ``(llm_output, model_name, raw_logs, agent_run_result)``.

    ``allow_fallback`` grants ONE extra attempt when the first raises,
    re-running on ``prompt_key="prompt_1"`` (the most constrained mode) under
    the ``deps.fallback_model`` provenance label. Note this re-rolls the PROMPT,
    not the model: ``create_aggregator_agent`` resolves the model from the
    ``aggregator`` tier slot and ignores ``model_name`` (see agent.py). What the
    retry buys is a simpler schema-shaped prompt and a fresh sample — which is
    what recovers an ``UnexpectedModelBehavior`` (structured-output retries and
    the JSON salvager both exhausted), the failure this guards. Retrieval has
    already been paid for by this point, so one more synthesis attempt beats
    shipping an apology on a turn whose search actually succeeded.

    The retry returns ``agent_run_result=None`` so self-correction is skipped:
    the correction turn recreates the agent on ``agg_input.prompt_key``, which
    the fallback's ``prompt_1`` message history no longer matches. Same
    reasoning as the DCR exception-fallback path.

    On hard failure (every attempt raised) returns a degraded placeholder and
    ``agent_run_result=None`` — there's no usable message history to thread
    into a correction turn.

    ``completion`` carries the completion rules onto both attempts: the user
    message still holds ``<prior_reports>``, whichever prompt reads it.
    """
    messages: list = []
    try:
        output, model, raw, result = await _attempt_single_shot(
            deps, user_message, stage_key, model_name, prompt_key,
            completion=completion, messages=messages,
        )
        return output, model, {stage_key: raw}, result
    except Exception as exc:  # noqa: BLE001
        logger.error("aggregator: %s LLM call failed: %s", stage_key, exc)
        raw_logs = {stage_key: f"ERROR: {exc!r}"}

        # LLM_CHAIN_V2: the retry starts after the provider the failed attempt
        # ended on (same model), and is skipped when none is left. Off: as before.
        retry = plan_agent_retry("aggregator", exc, messages) if allow_fallback else None
        if retry is not None and not retry.retry:
            logger.warning(
                "aggregator: no retry of %s after %s: no provider left after %s",
                stage_key, exc.__class__.__name__, retry.failed,
            )
        if retry is not None and retry.retry:
            fb_stage = f"{stage_key}_fallback"
            logger.warning(
                "aggregator: retrying %s on prompt_1 / %s after %s",
                stage_key,
                f"after {retry.failed}" if retry.model is not None else deps.fallback_model,
                exc.__class__.__name__,
            )
            _emit(deps, {
                "event": "single_shot_fallback",
                "stage": stage_key,
                "error_type": exc.__class__.__name__,
            })
            try:
                output, model, raw, _ = await _attempt_single_shot(
                    deps, user_message, fb_stage,
                    deps.fallback_model, "prompt_1",
                    completion=completion, model=retry.model,
                )
                raw_logs[fb_stage] = raw
                return output, model, raw_logs, None
            except Exception as exc2:  # noqa: BLE001
                logger.error(
                    "aggregator: %s fallback also failed: %s", stage_key, exc2,
                )
                raw_logs[fb_stage] = f"ERROR: {exc2!r}"

        placeholder = AggregatorLLMOutput(
            synthesis_md=(
                "## الخلاصة\n\nتعذّر توليد إجابة — يرجى إعادة المحاولة لاحقاً."
            ),
            used_refs=[],
            gaps=[_MODEL_FAILURE_GAP_AR],
            confidence="low",
        )
        return placeholder, model_name, raw_logs, None


async def _run_correction(
    deps: AggregatorDeps,
    *,
    model_name: str,
    prompt_key: str,
    prior_messages: Any,
    correction_msg: str,
    completion: bool = False,
) -> tuple[AggregatorLLMOutput, str]:
    """One bounded corrective turn that threads the primary's message history.

    The agent is recreated with the SAME prompt and SAME model as the primary
    call so the planner-chosen mode and model billing are preserved. The
    Pydantic AI ``message_history`` parameter carries the prior user prompt
    and the model's prior assistant turn (with its ``final_result`` tool
    call / text output) — the model then sees its own previous output and
    can patch it surgically.

    The ``correction_msg`` is the per-gate Arabic instruction emitted by
    :func:`aggregator.correction.build_correction_prompt`.

    Note: ``agent.instructions=`` (not ``system_prompt=``) means the system
    instructions are injected fresh by the framework each call and are NOT
    stored in message history — there is no duplication when re-running.
    """
    agent = create_aggregator_agent(
        prompt_key=prompt_key, model_name=model_name, file_refs=deps.file_refs,
    )
    _log_prompt(deps, prompt_key, correction_msg, stage="correction", completion=completion)
    with _completion_instructions(agent, prompt_key, deps, completion):
        result = await agent.run(correction_msg, message_history=prior_messages)
    _accrue_agg_usage(deps, result)
    raw = _stringify_result(result)
    return result.output, raw


async def _run_dcr_chain(
    agg_input: AggregatorInput,
    deps: AggregatorDeps,
    user_message: str,
    references: list[Reference],
    *,
    completion: bool = False,
) -> tuple[AggregatorLLMOutput, str, dict[str, str]]:
    """Draft → Critique → Rewrite on the primary model.

    Any stage raising propagates out (caller catches → single-shot fallback).
    """
    draft_agent, critique_agent, rewrite_agent = create_dcr_agents(
        model_name=deps.primary_model, file_refs=deps.file_refs,
    )

    raw_logs: dict[str, str] = {}

    _emit(deps, {"event": "dcr_draft_start"})
    _log_prompt(deps, "prompt_3_draft", user_message, "draft", completion=completion)
    with _completion_instructions(draft_agent, "prompt_3_draft", deps, completion):
        draft_result = await draft_agent.run(user_message)
    _accrue_agg_usage(deps, draft_result)
    raw_logs["draft"] = _stringify_result(draft_result)
    draft_output = draft_result.output

    critique_msg = (
        user_message
        + "\n\n<draft>\n"
        + draft_output.synthesis_md
        + "\n</draft>\n"
    )
    _emit(deps, {"event": "dcr_critique_start"})
    _log_prompt(deps, "prompt_3_critique", critique_msg, "critique", completion=completion)
    with _completion_instructions(critique_agent, "prompt_3_critique", deps, completion):
        critique_result = await critique_agent.run(critique_msg)
    _accrue_agg_usage(deps, critique_result)
    raw_logs["critique"] = _stringify_result(critique_result)
    critique_output = critique_result.output

    # Critique output's synthesis_md carries the critique JSON text; we pass it
    # verbatim into the rewrite stage so the model can act on it.
    rewrite_msg = (
        user_message
        + "\n\n<draft>\n" + draft_output.synthesis_md + "\n</draft>"
        + "\n\n<critique>\n" + critique_output.synthesis_md + "\n</critique>\n"
    )
    _emit(deps, {"event": "dcr_rewrite_start"})
    _log_prompt(deps, "prompt_3_rewrite", rewrite_msg, "rewrite", completion=completion)
    with _completion_instructions(rewrite_agent, "prompt_3_rewrite", deps, completion):
        rewrite_result = await rewrite_agent.run(rewrite_msg)
    _accrue_agg_usage(deps, rewrite_result)
    raw_logs["rewrite"] = _stringify_result(rewrite_result)

    return rewrite_result.output, deps.primary_model, raw_logs


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _validate(
    llm_output: AggregatorLLMOutput,
    references: list[Reference],
    agg_input: AggregatorInput,
    ref_to_sub_queries: dict[int, list[int]],
    prompt_key: str,
    final_references: list[Reference] | None = None,
) -> ValidationReport:
    return validate_llm_output(
        llm_output=llm_output,
        references=references,
        agg_input=agg_input,
        ref_to_sub_queries=ref_to_sub_queries,
        prompt_key=prompt_key,
        final_references=final_references,
    )


def _enrich_gaps(
    llm_gaps: list[str],
    agg_input: AggregatorInput,
) -> list[str]:
    """Append a programmatic gap entry per insufficient sub-query.

    The LLM's ``gaps`` field is preserved; we only add entries for
    insufficient sub-queries that the LLM didn't already mention. Match
    is by Arabic substring on the rationale or query text — strict
    enough to avoid false-positives, lenient enough to skip the LLM's
    paraphrases.
    """
    enriched: list[str] = list(llm_gaps)
    sub_queries = agg_input.sub_queries or []
    existing_blob = " || ".join(g for g in enriched if g)

    for sq in sub_queries:
        if getattr(sq, "sufficient", True):
            continue
        rationale = (getattr(sq, "rationale", "") or "").strip()
        sq_text = (getattr(sq, "query", "") or "").strip()
        marker = rationale or sq_text
        if not marker:
            continue
        # Skip if the LLM already surfaced this rationale/query in any gap.
        head = marker[:24]
        if head and head in existing_blob:
            continue
        domain = getattr(sq, "domain", "") or ""
        prefix = f"[{domain}] " if domain else ""
        enriched.append(f"لم تُغطَّ بشكل كافٍ: {prefix}{marker}")
        existing_blob = f"{existing_blob} || {marker}"

    return enriched


def _transition_line(
    agg_input: AggregatorInput,
    llm_output: AggregatorLLMOutput,
    synthesis: str,
) -> str:
    """The chat message's supersession sentence, ``""`` when there is none.

    The sentence describes the analysis, so a turn that ended on the failure
    placeholder gets none even though its prompt carried a block.
    """
    if not synthesis or _MODEL_FAILURE_GAP_AR in (llm_output.gaps or []):
        return ""
    return responder_line(collect_transitions(agg_input.ura))


def _compute_final_references(
    llm_output: AggregatorLLMOutput,
    references: list[Reference],
) -> list[Reference]:
    """Post-filter references to those the LLM actually cited.

    Mirrors the filter applied later when building the published artifact;
    extracted as a helper so validation can score against the same set
    that ships to the user.
    """
    cited_set: set[int] = set(llm_output.used_refs or []) | set(
        extract_cited_numbers(llm_output.synthesis_md or "")
    )
    if cited_set:
        return [r for r in references if r.n in cited_set]
    # Defensive: nothing detected as cited — keep the full list rather
    # than scoring against an empty panel.
    return references


def _log_prompt(
    deps: AggregatorDeps,
    prompt_key: str,
    user_message: str,
    stage: str,
    *,
    completion: bool = False,
) -> None:
    """Persist the exact system prompt + user message used for one LLM call.

    Writes to `prompt_{stage}.md` in the run log directory. Safe to call with
    deps.logger=None (no-op). Any I/O failure is logged but never raised —
    a prompt log failure must not kill a synthesis run.
    """
    if deps.logger is None:
        return
    try:
        system_prompt = get_aggregator_prompt(
            prompt_key, file_refs=deps.file_refs, completion=completion,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("aggregator: could not resolve prompt '%s' for log: %s", prompt_key, exc)
        return
    try:
        deps.logger.write_prompt(
            prompt_key=prompt_key,
            system_prompt=system_prompt,
            user_message=user_message,
            stage=stage,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("aggregator: write_prompt(%s) failed: %s", stage, exc)


def _check_wi_aliases(
    synthesis: str,
    agg_input: AggregatorInput,
    deps: AggregatorDeps,
) -> None:
    """Log every card alias the answer names that is not one of its prior reports.

    The text is never edited: the web links an alias only when the conversation
    has that card, so a wrong one stays plain text (supplementary_search.md §8.2).
    The event also carries the prompt version, for the run's record.
    """
    known = {a for r in agg_input.prior_reports for a in find_wi_aliases(r.alias)}
    named = find_wi_aliases(synthesis)
    unknown = [a for a in named if a not in known]
    if unknown:
        logger.warning(
            "aggregator: WI aliases not among the prior reports: %s (prior reports: %s)",
            unknown, sorted(known),
        )
    _emit(deps, {
        "event": "completion_aliases",
        "prompt_version": COMPLETION_PROMPT_VERSION,
        "prior_reports": len(agg_input.prior_reports),
        "named": named,
        "unknown": unknown,
    })


def _extract_thinking(synthesis_md: str) -> str:
    """Pull the first <thinking>...</thinking> block verbatim (for logs)."""
    import re
    m = re.search(r"<thinking>(.*?)</thinking>", synthesis_md,
                  re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _stringify_result(result: Any) -> str:
    """Serialize an AgentRunResult for raw logging."""
    try:
        return str(result.output.model_dump_json(indent=2, by_alias=False))
    except Exception:  # noqa: BLE001
        return str(result)


def _emit(deps: AggregatorDeps, event: dict) -> None:
    deps._events.append(event)
    if deps.emit_sse is not None:
        try:
            deps.emit_sse(event)
        except Exception as exc:  # noqa: BLE001
            logger.debug("aggregator: emit_sse failed: %s", exc)


def _empty_output(
    agg_input: AggregatorInput,
    deps: AggregatorDeps,
    duration_s: float,
) -> AggregatorOutput:
    """Return a minimal output when there are zero references to synthesize."""
    return AggregatorOutput(
        synthesis_md=(
            "## الخلاصة\n\n"
            "لا توجد نتائج قانونية كافية للإجابة عن هذا السؤال حالياً. "
            "يرجى إعادة صياغة السؤال أو تزويد مزيد من التفاصيل."
        ),
        references=[],
        confidence="low",
        gaps=["no_references_after_reranker"],
        disclaimer_ar=deps.disclaimer_ar,
        prompt_key=agg_input.prompt_key,
        model_used="none",
        validation=None,
        artifact=None,
    )
