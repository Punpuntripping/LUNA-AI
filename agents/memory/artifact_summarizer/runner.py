"""Runner for the artifact_summarizer agent.

Single LLM call. Best-effort: on any exception, returns a fallback output
with ``summary_md = content_md[:500]`` so the orchestrator always has
something to write to ``workspace_items.summary``.
"""
from __future__ import annotations

import logging
import time
from dataclasses import replace
from typing import Any

from agents.utils.tracking import track_stage
from shared.observability import get_logfire
from shared.workspace.file_refs import strip_file_tags

from .agent import (
    SUMMARIZER_LIMITS,
    create_artifact_summarizer,
    create_attachment_summarizer,
)
from .deps import ArtifactSummaryDeps
from .garble import reads_reversed
from .models import (
    CORRUPTED_DOC_TYPE,
    ArtifactSummaryInput,
    ArtifactSummaryOutput,
    AttachmentSummaryInput,
    AttachmentSummaryOutput,
)
from .prompts import build_attachment_user_message, build_user_message

logger = logging.getLogger(__name__)
_logfire = get_logfire()


_FALLBACK_LEN = 500

#: The summary of a reversed-text file when the model gave none (failed or empty
#: call): never a slice of the garbled text itself.
REVERSED_TEXT_SUMMARY_AR = (
    "النص المستخرج من هذا الملف مقلوب الحروف في كل كلماته (طبقة نص تالفة في ملف PDF)، "
    "فلا يُعتمد على شيء منه. يلزم نسخة أوضح من الملف."
)


async def handle_artifact_summary_turn(
    input: ArtifactSummaryInput,
    deps: ArtifactSummaryDeps,
) -> ArtifactSummaryOutput:
    """Run one summarize-artifact LLM call.

    Returns an ``ArtifactSummaryOutput`` whose ``summary_md`` is either the
    LLM's output or a truncated copy of ``content_md`` on failure. Never
    raises — the caller treats this as best-effort enrichment.
    """
    t0 = time.perf_counter()
    # A report's [F1·S7] / [F1] file tags are pointers for the report view only
    # (aggregator_file_refs.md §4.7): the chat summary reads the body without
    # them. A body with no tag is the same string.
    content_md = strip_file_tags(input.content_md)

    with track_stage(
        "artifact_summarizer.run",
        conversation_id=getattr(input, "conversation_id", None),
        agent_family="memory",
        kind=input.kind,
        title_chars=len(input.title or ""),
        describe_query_chars=len(input.describe_query or ""),
        content_md_chars=len(input.content_md or ""),
    ) as _ar_span:
        if not (input.content_md or "").strip():
            try:
                _ar_span.set_outcome("empty_content")
                _ar_span.set(fallback_used=True)
            except Exception:
                pass
            # Nothing to summarize. Return an empty fallback, no LLM call.
            return ArtifactSummaryOutput(
                summary_md="",
                fallback_used=True,
            )

        user_message = build_user_message(
            describe_query=input.describe_query,
            title=input.title,
            kind=input.kind,
            content_md=content_md,
            merged_reports=list(getattr(input, "merged_reports", None) or []),
            conversation_memory_md=input.conversation_memory_md,
        )

        agent = create_artifact_summarizer()

        try:
            result = await agent.run(user_message, usage_limits=SUMMARIZER_LIMITS)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "artifact_summarizer: LLM call failed (%s) — falling back to truncated content_md",
                exc,
            )
            try:
                _ar_span.set_outcome("llm_failed")
                _ar_span.set(**{
                    "fallback_used": True,
                    "error": str(exc),
                    "error.type": type(exc).__name__,
                })
            except Exception:
                pass
            return ArtifactSummaryOutput(
                summary_md=content_md[:_FALLBACK_LEN],
                fallback_used=True,
            )

        _ar_span.record_run(result, slot="artifact_summarizer")

        summary_md = (result.output.summary_md or "").strip()
        if not summary_md:
            logger.warning("artifact_summarizer: empty summary — using fallback")
            try:
                _ar_span.set_outcome("empty_output")
                _ar_span.set(fallback_used=True)
            except Exception:
                pass
            return ArtifactSummaryOutput(
                summary_md=content_md[:_FALLBACK_LEN],
                fallback_used=True,
            )

        usage = result.usage()
        details = dict(usage.details) if usage.details else {}
        tokens_reasoning = int(details.get("reasoning_tokens", 0) or 0)
        tokens_cached = int(getattr(usage, "cache_read_tokens", 0) or 0)

        model_used = _model_label_from_result(result)

        output = ArtifactSummaryOutput(
            summary_md=summary_md,
            tokens_in=int(usage.input_tokens or 0),
            tokens_out=int(usage.output_tokens or 0),
            tokens_reasoning=tokens_reasoning,
            tokens_cached=tokens_cached,
            model_used=model_used,
            fallback_used=False,
        )

        duration_s = time.perf_counter() - t0

        try:
            _ar_span.set_outcome("ok")
            _ar_span.set(**{
                "model_used": model_used,
                "tokens_in": output.tokens_in,
                "tokens_out": output.tokens_out,
                "tokens_reasoning": tokens_reasoning,
                "summary_chars": len(summary_md),
                "duration_s": round(duration_s, 3),
                "fallback_used": False,
            })
        except Exception:
            pass

        if deps.logger is not None:
            try:
                deps.logger.write_run(replace(input, conversation_memory_md=None), output, duration_s)
            except Exception as exc:  # noqa: BLE001
                logger.debug("artifact_summarizer: logger failed: %s", exc)

        return output


def _model_label_from_result(result: Any) -> str:
    """Best-effort: pull a provenance label from the AgentRunResult.

    FallbackModel doesn't reliably surface the model that actually fielded
    the request after the fact, so we fall back to the slot's intent
    label — accurate enough for telemetry since the slot is fixed.
    """
    try:
        # Try the new pydantic_ai attribute first; older versions expose it as
        # `_model`. Either way, the FallbackModel returns its current head.
        for attr in ("_model", "model"):
            model = getattr(result, attr, None)
            if model is None:
                continue
            name = getattr(model, "model_name", None) or getattr(model, "name", None)
            if name:
                return str(name)
    except Exception:  # noqa: BLE001
        pass
    return "artifact_summarizer:tier_2"


# Public alias matching the spec in the planning doc.
run_artifact_summary = handle_artifact_summary_turn


# ---------------------------------------------------------------------------
# Attachment flow — kind='attachment' (OCR-extracted uploaded documents).
#
# Same agent settings as the generic flow (see create_attachment_summarizer);
# only the prompt + output type differ. This runner produces a grounded title
# AND a context-aware summary. Best-effort, like the generic runner.
# ---------------------------------------------------------------------------


async def handle_attachment_summary_turn(
    input: AttachmentSummaryInput,
    deps: ArtifactSummaryDeps,
) -> AttachmentSummaryOutput:
    """Run one summarize-attachment LLM call.

    Returns an ``AttachmentSummaryOutput``. On failure the title falls back to
    the raw filename and the summary to a truncated copy of ``content_md`` —
    the caller treats this as best-effort enrichment and never sees a raise.
    """
    t0 = time.perf_counter()

    with track_stage(
        "artifact_summarizer.run_attachment",
        conversation_id=getattr(input, "conversation_id", None),
        agent_family="memory",
        filename_chars=len(input.filename or ""),
        conversation_context_chars=len(input.conversation_context or ""),
        content_md_chars=len(input.content_md or ""),
    ) as _ar_span:
        if not (input.content_md or "").strip():
            try:
                _ar_span.set_outcome("empty_content")
                _ar_span.set(fallback_used=True)
            except Exception:
                pass
            return AttachmentSummaryOutput(
                title=(input.filename or "").strip(),
                summary_md="",
                fallback_used=True,
            )

        user_message = build_attachment_user_message(
            filename=input.filename,
            content_md=input.content_md,
            conversation_context=input.conversation_context,
            conversation_memory_md=input.conversation_memory_md,
        )
        # Reversed throughout (garble.py): ``corrupted`` whatever the model says —
        # it reads such text back and would summarise it as clean (convo 71f57f5c).
        reversed_text = reads_reversed(input.content_md)

        agent = create_attachment_summarizer()

        try:
            result = await agent.run(user_message, usage_limits=SUMMARIZER_LIMITS)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "attachment_summarizer: LLM call failed (%s) — falling back to "
                "filename + truncated content_md",
                exc,
            )
            try:
                _ar_span.set_outcome("llm_failed")
                _ar_span.set(**{
                    "fallback_used": True,
                    "error": str(exc),
                    "error.type": type(exc).__name__,
                })
            except Exception:
                pass
            if reversed_text:
                return AttachmentSummaryOutput(
                    title=(input.filename or "").strip(),
                    summary_md=REVERSED_TEXT_SUMMARY_AR,
                    doc_type=CORRUPTED_DOC_TYPE,
                    fallback_used=True,
                )
            return AttachmentSummaryOutput(
                title=(input.filename or "").strip(),
                summary_md=input.content_md[:_FALLBACK_LEN],
                fallback_used=True,
            )

        _ar_span.record_run(result, slot="artifact_summarizer")

        title = (result.output.title or "").strip()
        summary_md = (result.output.summary_md or "").strip()
        context_link = (result.output.context_link or "").strip()
        doc_type = CORRUPTED_DOC_TYPE if reversed_text else (result.output.doc_type or "")
        if reversed_text and not summary_md:
            summary_md = REVERSED_TEXT_SUMMARY_AR
        if not summary_md:
            logger.warning("attachment_summarizer: empty summary — using fallback")
            try:
                _ar_span.set_outcome("empty_output")
                _ar_span.set(fallback_used=True)
            except Exception:
                pass
            return AttachmentSummaryOutput(
                title=title or (input.filename or "").strip(),
                summary_md=input.content_md[:_FALLBACK_LEN],
                context_link=context_link,
                doc_type=doc_type,
                fallback_used=True,
            )

        usage = result.usage()
        details = dict(usage.details) if usage.details else {}
        tokens_reasoning = int(details.get("reasoning_tokens", 0) or 0)
        tokens_cached = int(getattr(usage, "cache_read_tokens", 0) or 0)

        model_used = _model_label_from_result(result)

        output = AttachmentSummaryOutput(
            # Title falls back to the filename if the model emitted none —
            # never overwrite a real filename with an empty string.
            title=title or (input.filename or "").strip(),
            summary_md=summary_md,
            context_link=context_link,
            doc_type=doc_type,
            tokens_in=int(usage.input_tokens or 0),
            tokens_out=int(usage.output_tokens or 0),
            tokens_reasoning=tokens_reasoning,
            tokens_cached=tokens_cached,
            model_used=model_used,
            fallback_used=False,
        )

        duration_s = time.perf_counter() - t0

        try:
            _ar_span.set_outcome("ok")
            _ar_span.set(**{
                "model_used": model_used,
                "tokens_in": output.tokens_in,
                "tokens_out": output.tokens_out,
                "tokens_reasoning": tokens_reasoning,
                "title_chars": len(output.title),
                "doc_type": doc_type,
                "summary_chars": len(summary_md),
                "duration_s": round(duration_s, 3),
                "fallback_used": False,
            })
        except Exception:
            pass

        if deps.logger is not None:
            try:
                deps.logger.write_run(replace(input, conversation_memory_md=None), output, duration_s)
            except Exception as exc:  # noqa: BLE001
                logger.debug("attachment_summarizer: logger failed: %s", exc)

        return output


# Public alias matching the generic flow's naming.
run_attachment_summary = handle_attachment_summary_turn
