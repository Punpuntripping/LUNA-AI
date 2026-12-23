"""Central tier-based model assignment + provider fallback for all agents.

Every agent resolves its model through ``get_agent_model(slot)``, which returns
a Pydantic AI ``FallbackModel``. The chain walks both model families on the
primary provider, then both families on the fallback provider::

    (primary provider, primary family)
    (primary provider, fallback family)
    (fallback provider, primary family)
    (fallback provider, fallback family)

``FallbackModel`` advances on ``ModelAPIError`` only (4xx/5xx API errors) -
output-validation and tool-retry failures do NOT trigger provider fallback.

There are two providers (Alibaba primary, OpenRouter fallback) and two model
families per tier (Qwen primary, DeepSeek fallback). Every DeepSeek flash slot
additionally pins a ``head`` on Baseten (0731 or V4.1) or Wafer (V4.1), and the
V4.1 slots also pin the other host as ``backup``, so in practice Baseten/Wafer
serve first and Alibaba is the backup. Each agent declares an
intent via ``ModelPolicy``; ``AGENT_MODELS`` below is the single editable
control surface. (Embeddings are NOT governed here — see
``agents/utils/embeddings.py``, which stays on Alibaba DashScope.)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Literal, Union

from pydantic_ai.exceptions import FallbackExceptionGroup, ModelAPIError
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models.fallback import FallbackModel

from agents.model_registry import create_model, get_model_config, registry_key_for
from shared import pricing
from shared.config import get_settings

logger = logging.getLogger(__name__)

Provider = Literal["alibaba", "openrouter"]
Tier = Literal["tier_1", "tier_2"]
Family = Literal["qwen", "deepseek"]
# Reasoning intent. "default" = leave thinking to the provider default (what
# every agent used historically). "medium" = explicit mid-effort thinking
# (cheaper/faster than max; used for slots that need real reasoning without
# ceiling latency). "max" = push the cell to its provider-specific reasoning
# ceiling (see _reasoning_settings); used for heavy-synthesis slots.
Reasoning = Literal["default", "medium", "max"]

# tier -> family -> provider -> model_registry key
TIERS: dict[str, dict[str, dict[str, str]]] = {
    "tier_1": {
        "qwen":     {"alibaba": "qwen3.6-plus",    "openrouter": "or-qwen3.6-plus"},
        "deepseek": {"alibaba": "deepseek-v4-pro", "openrouter": "or-deepseek-v4-pro"},
    },
    "tier_2": {
        "qwen":     {"alibaba": "qwen3.5-flash",     "openrouter": "or-qwen3.5-flash"},
        "deepseek": {"alibaba": "deepseek-v4-flash", "openrouter": "or-deepseek-v4-flash"},
    },
}

_OTHER_PROVIDER: dict[str, Provider] = {"alibaba": "openrouter", "openrouter": "alibaba"}
_OTHER_FAMILY: dict[str, Family] = {"qwen": "deepseek", "deepseek": "qwen"}

# Valid CLI ``--model`` override tokens (see :func:`apply_override`). Two name a
# model family, two name a provider; all keep the slot's tier fixed.
OVERRIDE_TOKENS: tuple[str, ...] = ("qwen", "deepseek", "alibaba", "openrouter")


@dataclass(frozen=True)
class ModelPolicy:
    """An agent's model intent.

    ``provider`` and ``primary`` name the head of the fallback chain; the
    fallback provider and family are derived automatically.

    ``head`` pins the FIRST cell to an explicit ``model_registry`` key,
    bypassing the ``TIERS`` lookup for that cell only. It exists so one slot can
    ride a newer model within its tier without dragging every other slot that
    shares the tier/family cell along (the tier_2 qwen cell is the reranker's
    HEAD but also the second fallback cell of every ``_FLASH`` slot). The
    fallback cells are still derived from ``TIERS``, so a pinned head degrades
    into the normal chain on a provider error. A CLI ``--model`` token clears it
    — an explicit override replaces the head outright (see
    :func:`apply_override`).

    ``backup`` pins the SECOND cell to an explicit key, right after ``head`` —
    used to put the same model on another host ahead of the Alibaba cell (e.g.
    V4.1 on Wafer behind V4.1 on Baseten). Cleared with ``head`` by an override.
    """

    tier: Tier
    provider: Provider = "alibaba"
    primary: Family = "qwen"
    reasoning: Reasoning = "default"
    head: str | None = None
    backup: str | None = None


#: The single cross-provider safety net for every chain. One cheap, fast,
#: reliable OpenRouter model — used instead of walking the OpenRouter family
#: matrix (the old 2×2 chain's OR cells caused tool_choice/availability
#: failures and added no value over a single dependable fallback).
_CROSS_PROVIDER_FALLBACK: dict[Provider, str] = {
    "alibaba": "or-deepseek-v4-flash",   # normal case: Alibaba primary → OR net
    "openrouter": "deepseek-v4-flash",   # override: OR primary → Alibaba net
}


def resolve_chain(policy: ModelPolicy) -> list[str]:
    """Return the ordered ``model_registry`` keys for a policy's fallback chain.

    Two same-provider cells (primary family, then the other family) for local
    resilience, then a SINGLE cross-provider net. For the normal case (Alibaba
    primary — every agent today) that net is always ``or-deepseek-v4-flash``,
    regardless of the slot's tier or family. Replaces the old 4-cell 2×2 chain.

    ``policy.head``, when set, replaces the first cell only (the two fallback
    cells stay derived from ``TIERS``). A head served by a DIFFERENT provider
    than the policy's (e.g. the Baseten V4.1 head on an Alibaba policy) gets a
    3-cell chain instead: head → the slot's own primary cell (Alibaba,
    same family) → the cross-provider net (OpenRouter). The other-family cell
    is dropped — a qwen3.5-flash aggregator scored worst in the 2026-10-18 A/B.

    ``policy.backup``, when set, is inserted right after the head (e.g. Wafer
    V4.1 → Baseten V4.1 → Alibaba 0731 → OpenRouter).
    """
    fb_family = _OTHER_FAMILY[policy.primary]
    cells = TIERS[policy.tier]
    primary = cells[policy.primary][policy.provider]
    head = policy.head or primary
    pinned = [head] + ([policy.backup] if policy.backup else [])
    if head != primary and get_model_config(head).provider != policy.provider:
        return pinned + [primary, _CROSS_PROVIDER_FALLBACK[policy.provider]]
    return pinned + [
        cells[fb_family][policy.provider],
        _CROSS_PROVIDER_FALLBACK[policy.provider],
    ]


# ── Retry chain v2 (LLM_CHAIN_V2) ────────────────────────────────────────────
# Owner rule, 2026-12-18: a retry never changes model. It walks the SAME model
# across providers, Wafer → Baseten → OpenRouter → Alibaba, and a reply cut off
# at the token limit or empty moves on like an HTTP error does. Plan:
# .claude/plans/llm_retry_same_model_next_provider.md (§1, §2, §4, §7).
#
#: One chain per MODEL, in the owner's provider order. Every cell of a chain
#: serves the same weights.
MODEL_CHAINS: dict[str, tuple[str, ...]] = {
    # All four hosts serve V4.1 Flash 1017 and accept max_tokens=60000 (probed
    # 2026-12-18; OpenRouter and Alibaba answered again on 12-19).
    "deepseek-v4.1-flash-1017": (
        "wafer-deepseek-v4.1-flash-1017",
        "baseten-deepseek-v4.1-flash-1017",
        "or-deepseek-v4.1-flash-1017",
        "alibaba-deepseek-v4.1-flash-1017",
    ),
    # No Wafer cell: Wafer lists only "DeepSeek-V4-Flash-0731-Fast", a different
    # serving of 0731 that was never tested here. No Baseten cell since 2026-12-23:
    # Baseten retires 0731 at 2026-12-24 01:00 UTC (every call then answers 404).
    "deepseek-v4-flash-0731": (
        "or-deepseek-v4-flash-0731",
        "deepseek-v4-flash",  # Alibaba, model id deepseek-v4-flash-0731
    ),
}
_MODEL_OF_KEY: dict[str, str] = {
    key: model for model, keys in MODEL_CHAINS.items() for key in keys
}


def chain_v2_enabled() -> bool:
    """``LLM_CHAIN_V2`` (shared/config.py). Off: every chain is built as before."""
    try:
        return bool(get_settings().LLM_CHAIN_V2)
    except Exception:
        return False


def chain_model_of(key: str) -> str | None:
    """The MODEL_CHAINS model a registry key serves, or None (a Qwen key etc.)."""
    return _MODEL_OF_KEY.get(key)


def resolve_chain_v2(policy: ModelPolicy) -> list[str]:
    """A policy's chain under LLM_CHAIN_V2: its head, then the SAME model on the
    other providers in MODEL_CHAINS order.

    The head stays where the policy puts it, so a slot that heads on Baseten
    (``_BASETEN_V41_*``, see the note there) keeps Baseten first and Wafer
    second. A head that is in no MODEL_CHAINS chain (the Qwen rerankers,
    ``form_drafter``) keeps today's chain: the rerankers keep their own chain by
    owner decision (D2, 2026-12-18).
    """
    head = policy.head or TIERS[policy.tier][policy.primary][policy.provider]
    model = _MODEL_OF_KEY.get(head)
    if model is None:
        return resolve_chain(policy)
    return [head] + [key for key in MODEL_CHAINS[model] if key != head]


#: Provider-URL fragment → model_registry provider name. pydantic-ai names every
#: OpenAI-compatible host "openai", so the URL is what tells them apart.
_HOST_OF_URL: tuple[tuple[str, str], ...] = (
    ("wafer", "wafer"),
    ("baseten", "baseten"),
    ("openrouter", "openrouter"),
    ("dashscope", "alibaba"),
    ("aliyuncs", "alibaba"),
)


def host_of_response(response: ModelResponse) -> str | None:
    """The registry provider (wafer/baseten/openrouter/alibaba) that served a
    reply, read from its ``provider_url``; None when unknown."""
    url = (getattr(response, "provider_url", None) or "").lower()
    for fragment, host in _HOST_OF_URL:
        if fragment in url:
            return host
    name = (getattr(response, "provider_name", None) or "").lower()
    return "openrouter" if name == "openrouter" else None


def key_of_response(response: ModelResponse) -> str | None:
    """The registry key of the cell that served a reply: the echoed model name
    resolved on the serving host. Falls back to the echo itself."""
    name = getattr(response, "model_name", None)
    if not name:
        return None
    return registry_key_for(name, provider=host_of_response(response)) or name


def _rejection_reason(response: ModelResponse) -> str | None:
    """Why a reply must go to the next provider, or None to accept it.

    A reply cut at the token limit is never usable: with no text it raises
    "Model token limit exceeded" (the 2026-12-18 incident), with text it is a
    truncated answer or a broken tool call. An empty reply (no text, no tool
    call — e.g. thinking only) would make pydantic-ai re-prompt, and that
    re-prompt starts back at the first cell. Both move on instead.
    """
    if response.finish_reason in ("length", "content_filter", "error"):
        return str(response.finish_reason)
    if not response.tool_calls and not (response.text or "").strip():
        return "empty"
    return None


def _record_rejected(slot: str | None, response: ModelResponse, reason: str) -> None:
    """Log a rejected reply and put it in the ledger (llm_calls) at $0.

    The provider billed us for it, so its tokens belong in the ledger (plan §7).
    The quota reads ``cost_usd``, so the row costs the user nothing;
    scripts/model_consumption.py re-prices it from the tokens. ``agent_family``
    stays NULL so no per-family count (count_user_deep_searches) sees it.
    Never raises.
    """
    try:
        usage = response.usage
        tokens_out = int(getattr(usage, "output_tokens", 0) or 0)
        logger.warning(
            "agent_models: %s: %s on %s rejected (%s, %d output tokens) → next provider",
            slot or "?", response.model_name, host_of_response(response) or "?", reason, tokens_out,
        )
        from agents.utils.usage_sink import record_call

        details = getattr(usage, "details", None) or {}
        record_call(
            agent=slot or "unknown",
            model=key_of_response(response),
            subtype=f"fallback_rejected:{reason}",
            tokens_in=int(getattr(usage, "input_tokens", 0) or 0),
            tokens_out=tokens_out,
            tokens_reasoning=int(details.get("reasoning_tokens", 0) or 0),
            tokens_cached=int(getattr(usage, "cache_read_tokens", 0) or 0),
            cost_usd=0.0,
            outcome="rejected",
        )
    except Exception:
        logger.debug("agent_models: recording a rejected reply failed", exc_info=True)


def record_failed_run(
    stage: str,
    slot: str | None,
    usage: object | None,
    messages: list | None = None,
) -> None:
    """Put a run that RAISED in the ledger at $0 (plan §7): its finished requests
    were billed by the provider, but no row was ever written for them.

    LLM_CHAIN_V2 only, and only for a slot on a v2 chain: off, failed runs stay
    out of the ledger as before. ``usage`` is the ``RunUsage`` the caller passed
    into ``agent.run(usage=...)``. ``messages`` (a capture_run_messages list)
    names the model that served the last reply; without it the slot's head is
    used. ``cost_usd`` stays 0 so the user is never charged for a failure;
    scripts/model_consumption.py re-prices it from the tokens. Never raises.
    """
    try:
        if not slot or not slot_on_chain_v2(slot) or usage is None:
            return
        tokens_in = int(getattr(usage, "input_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "output_tokens", 0) or 0)
        if not tokens_in and not tokens_out:
            return
        from agents.utils.usage_sink import record_call

        details = getattr(usage, "details", None) or {}
        record_call(
            agent=stage,
            model=fired_model(messages) or primary_model_of_slot(slot),
            subtype="failed_run",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            tokens_reasoning=int(details.get("reasoning_tokens", 0) or 0),
            tokens_cached=int(getattr(usage, "cache_read_tokens", 0) or 0),
            requests=int(getattr(usage, "requests", 0) or 0) or 1,
            cost_usd=0.0,
            outcome="error",
        )
    except Exception:
        logger.debug("agent_models: recording a failed run failed", exc_info=True)


def _reply_check(slot: str | None):
    """A FallbackModel response handler for ``slot``: True sends the reply to
    the next cell. pydantic-ai recognises a response handler by its first
    parameter's annotation, which must resolve to exactly ``ModelResponse``."""

    def reject_cut_or_empty(response: ModelResponse) -> bool:
        reason = _rejection_reason(response)
        if reason is None:
            return False
        _record_rejected(slot, response, reason)
        return True

    return reject_cut_or_empty


#: Which OpenRouter hosts may serve a call. ``require_parameters``: only endpoints
#: that honour every parameter sent (the 60k cap above all). ``zdr`` +
#: ``data_collection: deny``: only hosts that neither keep prompts nor train on
#: them — users' files go through here and privacy-ar.md promises exactly that.
_OPENROUTER_ROUTING: dict[str, object] = {
    "require_parameters": True,
    "data_collection": "deny",
    "zdr": True,
}


def _cell_settings_v2(key: str, reasoning: Reasoning) -> dict | None:
    """A v2 chain cell's settings: :func:`_cell_settings`, plus two things the
    OpenRouter/Alibaba cells need to behave like the Wafer/Baseten cells.

    * Thinking on at every level. Wafer and Baseten think at "default" too
      (see _reasoning_settings); OpenRouter only thinks when asked.
    * OpenRouter ``provider`` routing: see ``_OPENROUTER_ROUTING``.
    """
    settings = _cell_settings(key, reasoning)
    if get_model_config(key).provider != "openrouter":
        return settings
    settings = dict(settings or {})
    extra = dict(settings.get("extra_body") or {})
    extra.setdefault("reasoning", {"enabled": True})
    extra["provider"] = dict(_OPENROUTER_ROUTING)
    settings["extra_body"] = extra
    return settings


# Qwen-family thinking ceiling applied when reasoning="max". Qwen (and Kimi) are
# the only DashScope families that honor ``thinking_budget``, and it is a CEILING
# (max tokens the model MAY spend thinking), never a floor — no provider exposes
# a reasoning floor. 24k gives ample room above a ~10k target without risking the
# model's max-CoT length. DeepSeek-on-Alibaba ignores thinking_budget and instead
# takes ``reasoning_effort`` (high|max; "xhigh" aliases to "max").
_MAX_THINKING_BUDGET = 24_000
# Mid-effort Qwen thinking ceiling for reasoning="medium" — enough for grammar/
# agreement reasoning without max-effort latency.
_MEDIUM_THINKING_BUDGET = 8_000
# Baseten reasoning ceiling — a CEILING like the Qwen budgets. Kept BELOW the
# per-reply cap (_DEEPSEEK_OUTPUT_CAP) so thinking can never fill the whole reply
# and leave no answer (the prod aggregator thinks ~12k, peaks ~22-29k; answers
# need ~4-13k after that). Was 60k (= the cap) until 2026-12-18.
_BASETEN_REASONING_CEILING = 45_000
# Per-reply output cap on every DeepSeek cell (2026-12-18). With no cap each host
# used its own default, and some Wafer backends default to 8,192 tokens: at
# reasoning_effort=max the thinking alone fills that, the reply ends
# finish_reason=length with no text, and the aggregator/writer fail (12-18 16:04
# incident). Probed 12-18: Wafer, Baseten and Alibaba accept 60,000 and stop at
# exactly that (pydantic-ai sends it as max_completion_tokens); every OpenRouter
# V4.1 endpoint allows ≥65,536. Qwen cells (the rerankers) get no cap: not probed.
# An agent-level max_tokens still wins (shallow merge): planners/angle_mapper
# 65,536, segmenter 200,000, anon_ask 700. The run-level net stays the shared
# OUTPUT_TOKENS_CAP (agents/utils/usage_limits.py).
_DEEPSEEK_OUTPUT_CAP = 60_000


def _reasoning_settings(key: str, reasoning: Reasoning) -> dict | None:
    """Per-cell ``model_settings`` that set a FallbackModel cell's reasoning level.

    Each provider/family exposes a DIFFERENT reasoning control, and a single
    agent-level ``model_settings`` dict cannot serve all four cells — so the tier
    system bakes the right ``extra_body`` onto each cell by resolved registry key
    (value depends on the level — max vs medium):

      * DeepSeek V4 on Alibaba  -> ``reasoning_effort="max"|"medium"`` + ``thinking.type``
        (OpenAI-compatible DashScope; "xhigh" aliases to "max" server-side).
      * Qwen on Alibaba         -> ``enable_thinking`` + ``thinking_budget``
        (ceiling: 24k for max, 8k for medium).
      * Any family on OpenRouter -> ``reasoning.effort="xhigh"|"medium"``.

    Returns ``None`` for ``reasoning="default"`` so non-flagged slots keep their
    historical provider-default thinking behavior (no settings attached).

      * DeepSeek on Baseten     -> ``chat_template_kwargs.thinking`` (on at every
        level, matching Alibaba's thinking-on default) + ``reasoning_effort``
        high|max + ``reasoning.max_tokens``. Baseten hard-cuts thinking at
        ~4096 tokens unless ``reasoning.max_tokens`` is sent — verified
        2026-10-18; thinking_budget / max_thinking_tokens do NOT lift it.
      * DeepSeek on Wafer       -> ``reasoning_effort`` high|max at EVERY level.
        Wafer serves V4.1 1017 with reasoning OFF ("none") unless an effort is
        sent, so "default" must send one to keep thinking on like the Baseten
        cell. No thinking cap (21k reasoning tokens seen 2026-11-11).
    """
    cfg = get_model_config(key)
    if cfg.provider == "wafer":
        return {"extra_body": {"reasoning_effort": "max" if reasoning == "max" else "high"}}
    if cfg.provider == "baseten":
        extra: dict = {
            "chat_template_kwargs": {"thinking": True},
            "reasoning": {"max_tokens": _BASETEN_REASONING_CEILING},
        }
        if reasoning != "default":
            extra["reasoning_effort"] = "max" if reasoning == "max" else "high"
        return {"extra_body": extra}
    if reasoning == "default":
        return None
    is_max = reasoning == "max"
    if cfg.provider == "openrouter":
        return {"extra_body": {"reasoning": {"effort": "xhigh" if is_max else "medium"}}}
    # Alibaba DashScope (OpenAI-compatible). DeepSeek-V4 on DashScope only
    # honors reasoning_effort ∈ {high, max}; "medium" is silently dropped and the
    # model falls back to default/minimal thinking (verified: medium expanders
    # thought ~0-450 reasoning tokens, i.e. at/below the default slots, while
    # reasoning_effort="max" produced 7k-17k). So map the non-max level to
    # "high", the valid mid-tier value.
    if "deepseek" in key:
        return {
            "extra_body": {
                "thinking": {"type": "enabled"},
                "reasoning_effort": "max" if is_max else "high",
            }
        }
    return {
        "extra_body": {
            "enable_thinking": True,
            "thinking_budget": _MAX_THINKING_BUDGET if is_max else _MEDIUM_THINKING_BUDGET,
        }
    }


def _cell_settings(key: str, reasoning: Reasoning) -> dict | None:
    """A chain cell's ``model_settings``: its reasoning dialect
    (:func:`_reasoning_settings`) plus, on DeepSeek cells, the per-reply output
    cap ``_DEEPSEEK_OUTPUT_CAP`` (top-level ``max_tokens``, not ``extra_body``)."""
    settings = _reasoning_settings(key, reasoning)
    if "deepseek" in key:
        settings = {**(settings or {}), "max_tokens": _DEEPSEEK_OUTPUT_CAP}
    return settings


def build_fallback_model(
    policy: ModelPolicy,
    *,
    slot: str | None = None,
    after: str | None = None,
) -> FallbackModel:
    """Build a Pydantic AI ``FallbackModel`` for a policy's 4-step chain.

    When ``policy.reasoning == "max"`` each cell is created with provider-specific
    reasoning settings baked on (see :func:`_reasoning_settings`); pydantic_ai
    merges those per-cell defaults under any agent/run-level ``model_settings``.

    Under LLM_CHAIN_V2, a policy whose head is in MODEL_CHAINS gets the v2 chain
    (:func:`resolve_chain_v2`), moves on from a cut-off or empty reply
    (:func:`_reply_check`, rejected replies go to the ledger under ``slot``) and
    makes ONE request per cell: the SDK's own retries (2 by default) would send
    the request to the provider that just failed again. ``after`` (a registry
    provider name, v2 only) drops every cell up to and including that
    provider's, for an agent-level retry; see :func:`get_agent_model_after`.
    """
    v2 = chain_v2_enabled() and chain_model_of(
        policy.head or TIERS[policy.tier][policy.primary][policy.provider]
    ) is not None
    keys = resolve_chain_v2(policy) if v2 else resolve_chain(policy)
    if v2 and after:
        hosts = [get_model_config(key).provider for key in keys]
        keys = keys[hosts.index(after) + 1:] if after in hosts else keys
        if not keys:
            raise NoProviderLeft(f"{slot or policy}: no provider after {after}")
    models = []
    for key in keys:
        settings = (_cell_settings_v2 if v2 else _cell_settings)(key, policy.reasoning)
        try:
            model = create_model(key, model_settings=settings)
        except ValueError:
            # Missing API key for an optional provider (e.g. BASETEN_API_KEY or
            # WAFER_API_KEY unset) — drop that cell, the rest of the chain serves.
            provider = get_model_config(key).provider
            if provider not in (_OPTIONAL_PROVIDERS_V2 if v2 else _OPTIONAL_PROVIDERS):
                raise
            logger.warning("agent_models: skipping %s (%s API key unset)", key, provider)
            continue
        if v2:
            _no_sdk_retries(model)
        models.append(model)
    if not models:
        raise NoProviderLeft(f"{slot or policy}: every provider's API key is unset")
    if not v2:
        return FallbackModel(models[0], *models[1:])
    return FallbackModel(
        models[0], *models[1:], fallback_on=[ModelAPIError, _reply_check(slot)]
    )


class NoProviderLeft(RuntimeError):
    """Raised when a v2 chain has no cell left to try (see ``after``)."""


def _no_sdk_retries(model: object) -> None:
    """One request per cell: the OpenAI SDK retries a 429/5xx/timeout twice on
    the SAME host before FallbackModel ever sees the error. ``max_retries`` is
    read per request, so setting it on the cell's client is enough."""
    client = getattr(model, "client", None)
    if client is not None and hasattr(client, "max_retries"):
        client.max_retries = 0


#: Hosts whose cells are skipped (not fatal) when their API key is unset.
_OPTIONAL_PROVIDERS = ("baseten", "wafer")
#: v2: OpenRouter and Alibaba too — a missing key drops that cell, the chain
#: still serves from the rest.
_OPTIONAL_PROVIDERS_V2 = ("baseten", "wafer", "openrouter", "alibaba")


# slot -> policy -- THE per-agent control surface. Edit tiers/providers here.
#
# EXPERIMENT (2026-05-28): every former tier_1 qwen3.6-plus slot is temporarily
# flipped to deepseek-v4-flash (tier_2, deepseek-primary) to A/B the cheap/fast
# model across the pipeline. The router (flipped 2026-06-14) now runs on the same
# _FLASH policy too — nothing is left on tier_1.
# Rerankers stay tier_2 qwen-primary (never were 3.6-plus); as of 2026-08-31 their
# head is pinned to qwen3.7-flash (see _RERANKER). Revert via git to
# restore the all-tier_1 baseline.
#
# 2026-10-22: every flash slot heads on the SAME 0731 model served by Baseten;
# Alibaba is backup only. Chain: 0731 (Baseten) → 0731 (Alibaba) →
# or-deepseek-v4-flash (OpenRouter) — resolve_chain's cross-provider-head rule.
# In the 2026-10-18 A/B Baseten 0731 ran turns in 213s vs 333s on Alibaba, at a
# lower list price ($0.13/$0.26 vs $0.14/$0.28). Revert = drop `head=`.
#
# 2026-12-23 (owner): the 0731 head moved to OpenRouter, same model, because
# Baseten retires 0731 at 2026-12-24 01:00 UTC. Chain under LLM_CHAIN_V2: 0731
# (OpenRouter) → 0731 (Alibaba). OpenRouter picks the host per call; every call
# is limited to zero-data-retention hosts (_OPENROUTER_ROUTING).
_OR_FLASH = "or-deepseek-v4-flash-0731"
_FLASH = ModelPolicy("tier_2", primary="deepseek", head=_OR_FLASH)
# Same flash head, but reasoning pushed to the provider ceiling (deepseek
# reasoning_effort=max / qwen+openrouter equivalents). Used for the two heavy-
# synthesis slots — the deep_search aggregator and the writing_executor.
_FLASH_MAX = ModelPolicy("tier_2", primary="deepseek", reasoning="max", head=_OR_FLASH)
# Flash head with mid-effort reasoning — used by the artifact_editor slot.
_FLASH_MEDIUM = ModelPolicy("tier_2", primary="deepseek", reasoning="medium", head=_OR_FLASH)
# The two reranker slots. Qwen-primary tier_2, but pinned to qwen3.7-flash
# rather than the tier's qwen3.5-flash cell (2026-08-31). 3.7-flash is the
# newer flash generation and ~3x cheaper on both legs ($0.03/$0.13 vs
# $0.10/$0.40 per 1M, Singapore base tier). `head` scopes the swap to these two
# slots: the tier_2 qwen CELL is also the second fallback of every `_FLASH`
# slot, and moving that too would change fallback behaviour pipeline-wide for a
# reranker change. Fallbacks here stay deepseek-v4-flash → or-deepseek-v4-flash.
# Revert = drop the `head=` kwarg.
_RERANKER = ModelPolicy("tier_2", head="qwen3.7-flash")
# DeepSeek V4.1 Flash 1017 on Baseten (2026-10-18). Blind A/B on 10 gold
# questions: 7.5/10 vs 5.9 for the 0731 flash, mostly completeness + grounding;
# ~2.4× cost per deep_search turn ($0.30/$1.20 per 1M). Chain: V4.1 (Baseten) →
# deepseek-v4-flash (Alibaba) → or-deepseek-v4-flash (OpenRouter) (see
# resolve_chain's cross-provider-head rule). Revert = point the slots back at
# _FLASH_MAX / _FLASH_MEDIUM.
_V41 = "baseten-deepseek-v4.1-flash-1017"
# The same V4.1 Flash 1017 on Wafer (2026-11-11). Aggregator A/B on 5 real prod
# inputs: quality tie (blind judges 7.4 vs 7.6), ~30% slower decode (109 vs 157
# tok/s), 61% cheaper ($0.13/$0.50 vs $0.30/$1.20 per 1M), ZDR on every request.
_WAFER_V41 = "wafer-deepseek-v4.1-flash-1017"
# Every V4.1 slot heads on Wafer: V4.1 (Wafer) → V4.1 (Baseten) → 0731
# (Alibaba) → OR. Router / expanders / artifact_analyzer since 2026-11-11; the
# heavy synthesis slots (aggregator, agent_writer) followed on 2026-11-18 (owner
# decision), after a week of Wafer serving the light slots with no errors.
# Max = aggregator + agent_writer; medium = the expanders; default = router and
# artifact_analyzer (Wafer sends reasoning_effort=high for "default" — see
# _reasoning_settings). Revert the synthesis slots = swap head/backup on
# _WAFER_V41_MAX.
_WAFER_V41_MAX = ModelPolicy("tier_2", primary="deepseek", reasoning="max", head=_WAFER_V41, backup=_V41)
_WAFER_V41_MEDIUM = ModelPolicy("tier_2", primary="deepseek", reasoning="medium", head=_WAFER_V41, backup=_V41)
_WAFER_V41_DEFAULT = ModelPolicy("tier_2", primary="deepseek", head=_WAFER_V41, backup=_V41)
# Back on Baseten (owner, 2026-12-03): both expanders and the planners. Since
# ~2026-11-28 Wafer's serving of V4.1 corrupts output: an offline replay of the
# prod case expander gave runaway sub-queries (up to 185k chars, leaked
# tool-call chatter) on 20/63 Wafer calls vs 0/64 on Baseten, same weights and
# prompt. Two blind A/B rounds (12-03) put the planner at 6.4 (Wafer) vs 7.4
# (Baseten), and foreign-script/markup leaks («Зна», «presso», «</final_result>»)
# came from Wafer only (5/30 vs 0/30). Wafer stays the backup cell, so a Baseten
# 429 falls over to it. Revert = point the slots back at _WAFER_V41_MEDIUM /
# _WAFER_V41_DEFAULT.
_BASETEN_V41_MEDIUM = ModelPolicy("tier_2", primary="deepseek", reasoning="medium", head=_V41, backup=_WAFER_V41)
_BASETEN_V41_DEFAULT = ModelPolicy("tier_2", primary="deepseek", head=_V41, backup=_WAFER_V41)

AGENT_MODELS: dict[str, Union[ModelPolicy, FallbackModel]] = {
    "planner_decider":            _FLASH,
    "planner_responder":          _FLASH,
    "aggregator":                 _WAFER_V41_MAX,
    "agent_writer":               _WAFER_V41_MAX,
    # Layer-2 Major planner that sits in front of writing_executor.
    # Talks to the user (ask_user, present_plan_for_approval), inspects prior-WI
    # content on demand via unfold_workspace_item, and hands a WriterPackage to
    # the writing executor at the end. Multi-turn loop per user turn (capped at
    # 3 present_plan_for_approval cycles). Output is a discriminated
    # list[PlannerDecision | DeferredToolRequests]; same shape as the
    # deep_search planner. See .claude/plans/writer_planner.md.
    "writer_planner_decider":     _FLASH,
    # The planner that owns all writing (.claude/plans/writer_lead_drafts.md): used
    # instead of ``writer_planner_decider`` while WRITER_LEAD_ENABLED covers the user.
    "writer_lead":                _BASETEN_V41_DEFAULT,
    "router":                     _WAFER_V41_DEFAULT,  # V4.1 (Wafer) → V4.1 (Baseten) → deepseek-v4-flash (Alibaba) → or-deepseek-v4-flash
    # The three deep_search expanders run at fixed medium reasoning (baked per
    # provider/family by _reasoning_settings — deepseek reasoning_effort=medium,
    # qwen enable_thinking+8k budget, openrouter reasoning.effort=medium). The
    # planner no longer varies expander effort. reg + case expanders head on
    # V4.1 (it writes more sub-queries → ~40% more reranker calls per turn),
    # served by Wafer 2026-11-11 → 2026-12-03, back on Baseten V4.1 since (Wafer
    # as backup — see _BASETEN_V41_MEDIUM).
    "reg_compliance_expander":        _BASETEN_V41_MEDIUM,
    "reg_compliance_reranker":        _RERANKER,
    "reg_compliance_aggregator":      _FLASH,
    "case_search_expander":       _BASETEN_V41_MEDIUM,
    # NOT on _RERANKER yet — deliberately still the tier's qwen3.5-flash cell.
    # The qwen3.7-flash swap was validated ONLY on the reg family: 3.7 under the
    # un-recalibrated prompt collapsed downstream recall (0.59 vs 0.89 of the
    # chunks the final answers actually cited), and only the paired reg prompt
    # recalibration brought it back to parity. case_search has its own schema and
    # its own scarcity calibration, and the replay harness has not been extended
    # to it — so moving it would ship the same unmeasured risk into the judgments
    # family. Flip to _RERANKER once scripts/reranker_model_ab.py covers it.
    "case_search_reranker":       ModelPolicy("tier_2"),
    "case_search_aggregator":     _FLASH,
    # Tier_2 DeepSeek-primary with reasoning enabled — runs once per published
    # workspace item to produce an agent-facing coverage summary.
    "artifact_summarizer":        _FLASH,
    # Tier_2 DeepSeek-primary — Layer-4 attachment segmenter: maps an OCR'd
    # attachment over 5k chars into labelled, value-rated paragraph ranges (no
    # rewriting). Same policy as artifact_summarizer (the experiments ran on that
    # slot), its own slot so it can move independently.
    # See .claude/plans/attachment_segmentation.md §4.4.
    "attachment_segmenter":       _FLASH,
    # Tier_2 DeepSeek-primary — Layer-4 angle mapper (خريطة الأوجه): reads one
    # segmented attachment and names the lines of argument worth a deep search
    # (strengthen / attack / answer), each pointing at the segmenter's sections.
    # V4.1 on Wafer (Baseten V4.1 backup) — the model every angle run was tested on
    # (2026-11-21). Wafer's output maximum is 65,536: the agent sends it as
    # max_tokens; the shared OUTPUT_TOKENS_CAP still bounds the run.
    # See .claude/plans/relationship_map.md §4.1.
    "angle_mapper":               _WAFER_V41_DEFAULT,
    # «بحث شامل» (extended search, .claude/plans/extended_search.md). Layer-2
    # planner that reads the angle map and plans 1..N parallel searches inside a
    # budget mode picked by code (D20–D23) — V4.1, the model every
    # budget-planner run was tested on (D2, 2026-11-23); on Baseten since 12-03. The merger (Layer-3)
    # turns the N reports into one answer — the aggregator's policy (§4.6).
    "extended_planner":           _BASETEN_V41_DEFAULT,
    # The ONE deep-search planner (.claude/plans/one_planner.md, owner 2026-11-27):
    # the decider and the «بحث شامل» planner in one agent, on V4.1 — used instead of
    # ``planner_decider`` while ONE_PLANNER_ENABLED is on for the user.
    "deep_planner":               _BASETEN_V41_DEFAULT,
    "extended_merger":            _WAFER_V41_MAX,
    # The merger on three or more reports (owner 2026-11-28: "use high instead of
    # max"): Wafer reasoning_effort=high. A live 3-report merge took 246 s and 50k
    # output tokens at max; the blind high-vs-max test (11-27) found high slightly
    # weaker on 3 of 4 cases but 20–25% faster with half the thinking.
    "extended_merger_many":       _WAFER_V41_MEDIUM,
    # Tier_2 DeepSeek-primary — Layer-4 librarian that verdicts workspace_items
    # against a caller's query. Two LLM calls max per analyze() invocation
    # (one per family: refs vs meta). Short structured outputs — reasoning
    # mode is OFF (see .claude/plans/item_analyzer_v2.md §6).
    "item_analyzer":              _FLASH,
    # Tier_2 DeepSeek-primary — Layer-4, decides whether prior reports already
    # answer a follow-up (plan artifact_analyzer.md). Default reasoning, not
    # medium: on 17 real cases medium took twice as long and was the one that
    # produced a false «sufficient», the error this agent must not make
    # (2026-11-02). Moved from V4 Flash 0731 to V4.1 on Wafer by owner decision
    # (2026-11-11). Also the model of the prior-report reply
    # (agents/responder/prior_report.py passes this policy as its override).
    "artifact_analyzer":          _WAFER_V41_DEFAULT,
    # Tier_2 DeepSeek-primary — Layer-4 search assessor
    # (.claude/plans/search_assessor_threads.md): after each deep-search report,
    # scores the request and the file's threads (1–5) and drafts follow-up
    # questions; a merge mode unifies a «بحث شامل». The same judging job as the
    # artifact_analyzer (is it answered, what is missing), so the same V4.1 policy.
    # Runs in the background after the reply; nothing waits for it.
    "search_assessor":            _WAFER_V41_DEFAULT,
    # Tier_2 DeepSeek-primary — Layer-4 memory agent that compacts the oldest span
    # of a conversation into a single carry-forward summary (user intent + produced
    # WIs + open threads). One LLM call per compaction, fires at most once per turn
    # and only above the 10k-token threshold. reasoning=medium: the job is inference
    # over a long noisy span (what is the user actually after?), not extraction —
    # but it does not warrant max-effort latency in a pre-router hook.
    "convo_compactor":            _FLASH_MEDIUM,
    # Tier_2 DeepSeek-primary — Layer-4 memory agent, one run per user message.
    # Turns what the user said into add/update/remove ops on the hidden
    # conversation memory. A task waits for it (60s ceiling), so plain _FLASH.
    # See .claude/plans/conversation_memory_agent.md.
    "convo_memory_writer":        _FLASH,
    # Tier_2 DeepSeek-primary — Layer-4 transformer that cleans ONE raw legal
    # document into a reusable, placeholder'd, uniquely-titled template saved to
    # user_templates. One LLM call per ingestion; deepseek-flash can emit the
    # two-field output as text → a TextOutput JSON salvager avoids the retry.
    # See .claude/plans/writer_planner_user_templates.md §Wave D.
    "template_ingester":          _FLASH,
    # Tier_2 DeepSeek-primary — Layer-4 memory agent that distils HOW a user
    # writes (register, preferred length, counsel vs party, verbatim legal terms)
    # into a small identifier-free profile for the unified responder. Runs
    # async after a turn every STYLE_PROFILE_EVERY_N user messages. Short
    # five-field structured output → plain _FLASH (no reasoning bump).
    # See .claude/plans/unified_responder.md §7.
    "style_profiler":             _FLASH,
    # Tier_2 DeepSeek-primary — the anonymous «اسأل ريحان» popup on public SEO
    # library pages (backend/app/services/ask_service.py). One short call per
    # anon question, grounded ONLY in the current page's content (no
    # deep_search). Kill-switched via ANON_ASK_ENABLED (default off).
    "anon_ask":                   _FLASH,
    # Tier_2 DeepSeek-primary — runs once per deep_search invocation, in parallel
    # with the expanders, to pick the 2-5 sector AND-filter. Replaces the old
    # planner_decider.sectors output (decider had no visibility into per-sector
    # corpus contents — diagnosed in conv faa3b71e). DeepSeek-flash is fast and
    # cheap; the call is short (two-field structured output).
    "sector_picker":              _FLASH,
    # ── simple_search — the lookup family (.claude/plans/simple_search_family.md §3)
    # Layer-2 Major. Resolves WHICH legal object the user is pointing at:
    # deterministic title/number resolution, manual search, ask_user on
    # ambiguity. Tool orchestration, not legal reasoning — but the ambiguity
    # judgement ("did they mean the نظام or its لائحة?") is real inference, so
    # reasoning=medium rather than the provider default.
    "simple_search_searcher":     _FLASH_MEDIUM,
    # ── completion_search — the lookup helper (.claude/plans/completion_search.md §4.2)
    # Layer-3 Task when a planner calls it, a Layer-4 helper-frame step for
    # attachments. Splits a plain-words request into searches, picks the lookup
    # tool for each, rewords a name that did not match (≤3 attempts) and selects
    # handles; code opens the text and computes the confidence. Same policy as the
    # searcher it is built from: tool orchestration with one real judgement
    # ("which law does this name mean").
    "completion_search":          _FLASH_MEDIUM,
    # Layer-3 Task, called by the router as a tool (.claude/plans/attachment_agent.md).
    # Reads the user's uploaded files by outline → find → sections / pages, returns
    # quotes code checks word for word, and stages the edits the user asked for
    # (code applies them). Owner D10 (2026-11-27): Flash for now.
    "attachment_agent":           _FLASH,
    # Layer-3 Task. Opens ONE already-unfolded object and answers from it: it
    # validates the object is the one meant, writes the Arabic answer, and
    # decides whether a workspace card is warranted. Up to 3 run per turn (the
    # D4 fan-out). Deliberately NOT _FLASH_MAX — the deep_search aggregator
    # earns max reasoning by synthesizing across many ranked candidates; this
    # one holds a single document and the reasoning is bounded, which is the
    # whole point of the family costing less.
    "simple_search_synthesizer":  _FLASH_MEDIUM,
    # Layer-3 Task — the services path (.claude/plans/simple_search_compliance_path.md
    # §4). Stands in for the synthesizer on a government-service question: it
    # reads 5–15 numbered service candidates (title + summary, retrieved in code
    # by `search_topics`), opens ≤6 of them through `open_service` (card +
    # «الدليل الشامل», budgeted and sliced), and WRITES the artifact — or reverts
    # to the searcher with a reason. Same _FLASH_MEDIUM as the synthesizer it
    # replaces, deliberately: the family's whole premise is that it costs less,
    # and picking 1–2 main services out of 15 summaries is bounded reasoning. An
    # A/B against _WAFER_V41_MEDIUM is a follow-up (plan §9), not a precondition.
    "simple_search_compliance":   _FLASH_MEDIUM,
    # Layer-3 Task. Runs ONCE per lookup turn, after every synthesizer has
    # settled: it writes the chat bubble's lead-in and owns the publish gate for
    # the whole fan-out (the card decision used to be `wi_warranted`, emitted
    # per-document by a synthesizer that could not see the other documents —
    # .claude/plans/simple_search_responder.md §1.4/D2). Plain _FLASH, not
    # _FLASH_MEDIUM like the two agents around it: the searcher reasons about
    # ambiguous identity and the synthesizer about a whole document, while this
    # one holds bounded digests (1600 chars each) and emits two short Arabic
    # strings plus N card verdicts. Same policy as its deep_search counterpart,
    # `planner_responder`, which does the same job at the same shape.
    "simple_search_responder":    _FLASH,
    # Layer-2 voice — the UNIFIED responder (agents/responder/, plan
    # .claude/plans/unified_responder.md D1). One agent writes the chat bubble
    # for deep_search, simple_search and writing turns (one Agent per mode, one
    # cached prefix per mode). Same shape as the two slots it replaces
    # (`planner_responder`, `simple_search_responder` — removed only in the
    # plan's §9 cleanup), so the same plain _FLASH policy.
    "responder":                  _FLASH_MEDIUM,
    # Layer-3 task agent invoked as a router tool (edit_artifact) — one flash
    # call over a full injected artifact emitting a batched surgical-edit tool
    # call. reasoning=medium gives the Arabic grammar-agreement reasoning the
    # edits need without max-effort latency. See .claude/plans/artifact_editor.md.
    # V4.1 on Wafer since 2026-11-19 (owner) — was _FLASH_MEDIUM (0731).
    "artifact_editor":            _WAFER_V41_MEDIUM,
    # Tier_1 qwen-primary — the OFFLINE forms drafter (scripts/draft_forms.py,
    # SEO library Phase 3 نماذج wing). One capable-tier call per legal-form
    # template: it writes a formal, placeholder'd Saudi legal template plus its
    # free SEO layer (use-case + intro) and legal-basis citations. NOT in any
    # live chat path — it's a batch review-queue filler, and every drafted row is
    # written review_status='draft'/is_published=false pending human legal review.
    # Legal drafting wants the capable tier + real reasoning, so tier_1 with
    # medium reasoning (baked per family by _reasoning_settings, like the flash
    # medium slots); the multi-field structured output is salvaged via TextOutput
    # when a fallback cell emits JSON as text (same pattern as template_ingester).
    "form_drafter":               ModelPolicy("tier_1", primary="qwen", reasoning="medium"),
    # Tier_2 DeepSeek-primary (deepseek-v4-flash) — the OFFLINE شرح generator
    # (scripts/generate_sharh.py, SEO library Phase 3 مادة pages). One cheap flash
    # call per مادة produces a short (150–300 word) Arabic explanation cached in
    # seo_sharh. PREGENERATED for open-tier regs only — NOT in any live/anon path
    # (anon مادة pages render only the cached teaser; no LLM call on read). Output
    # is a single free-text field (no JSON schema → no salvager needed), so a plain
    # str-output Agent suffices. Flash is plenty for this templated explainer.
    "sharh_generator":            _FLASH,
}


def apply_override(slot: str, token: str | None) -> ModelPolicy:
    """Apply a CLI override token to a slot's base policy, staying within tier.

    ``token`` may name a family (``qwen``/``deepseek``) or a provider
    (``alibaba``/``openrouter``); it tweaks the head of the chain only. The tier
    is fixed by the slot - an agent can only use models within its tier.

    An override always clears ``policy.head``: the token names the cell the
    caller wants at the head, so a pinned key would silently win over it (and a
    provider flip would leave an Alibaba key pinned on an OpenRouter chain).
    So ``--model qwen`` on a reranker means "this tier's qwen family cell"
    (qwen3.5-flash), NOT the pinned qwen3.7-flash head.
    """
    base = AGENT_MODELS[slot]
    if not token:
        return base
    token = token.strip().lower()
    if token in ("qwen", "deepseek"):
        return replace(base, primary=token, head=None, backup=None)  # type: ignore[arg-type]
    if token in ("alibaba", "openrouter"):
        return replace(base, provider=token, head=None, backup=None)  # type: ignore[arg-type]
    raise ValueError(
        f"Invalid model override '{token}'. Expected one of: "
        f"qwen, deepseek, alibaba, openrouter (the agent is locked to its tier)."
    )


def get_agent_model(
    slot: str, override: ModelPolicy | str | None = None
) -> FallbackModel:
    """Resolve a slot to a ``FallbackModel``.

    ``override`` may be a :class:`ModelPolicy` or a CLI token string. A
    ``ModelPolicy`` whose tier differs from the slot's declared tier is rejected
    - agents are locked to their tier. Slots that store a pre-built
    ``FallbackModel`` (e.g. ``router``) do not support overrides.
    """
    base = AGENT_MODELS[slot]
    if isinstance(base, FallbackModel):
        if override is not None:
            raise ValueError(
                f"Slot '{slot}' uses a pre-built FallbackModel and does not "
                f"support model overrides."
            )
        return base
    if override is None:
        policy = base
    elif isinstance(override, str):
        policy = apply_override(slot, override)
    else:
        if override.tier != base.tier:
            raise ValueError(
                f"Override tier '{override.tier}' does not match slot '{slot}' "
                f"tier '{base.tier}' - agents are locked to their tier."
            )
        policy = override
    return build_fallback_model(policy, slot=slot)


def get_agent_model_after(slot: str, failed: str | None) -> FallbackModel | None:
    """The slot's chain for an AGENT-LEVEL retry: it starts after ``failed``
    (the registry provider of the reply the failed attempt ended on, from
    :func:`last_host`), so the retry never goes back to that provider.

    Returns None when no provider is left: the caller degrades instead of
    retrying. Off LLM_CHAIN_V2, or for a slot outside MODEL_CHAINS (the
    rerankers), or with ``failed`` unknown, this is today's chain from the top.
    """
    base = AGENT_MODELS[slot]
    if isinstance(base, FallbackModel):
        return base
    try:
        return build_fallback_model(base, slot=slot, after=failed)
    except NoProviderLeft:
        return None


@dataclass(frozen=True)
class AgentRetry:
    """What an agent-level retry does after a failed attempt (plan §5).

    ``retry`` False: no provider is left to try, degrade instead. ``model``:
    run the retry on this chain (``agent.run(model=...)``); None keeps the
    agent's own model, today's behaviour. ``failed``: the provider the failed
    attempt ended on, for the log line.
    """

    retry: bool
    model: FallbackModel | None = None
    failed: str | None = None


def slot_on_chain_v2(slot: str) -> bool:
    """True when LLM_CHAIN_V2 is on and ``slot``'s head is in MODEL_CHAINS."""
    base = AGENT_MODELS.get(slot)
    if not chain_v2_enabled() or not isinstance(base, ModelPolicy):
        return False
    return chain_model_of(base.head or TIERS[base.tier][base.primary][base.provider]) is not None


def plan_agent_retry(
    slot: str,
    exc: BaseException,
    messages: list | None,
    used: FallbackModel | None = None,
) -> AgentRetry:
    """Decide an agent-level retry of ``slot`` after ``exc``.

    ``messages`` is the failed attempt's ``capture_run_messages()`` list;
    ``used`` the chain that attempt ran on when it was not the slot's own (an
    earlier retry). Off LLM_CHAIN_V2 (or for a slot outside MODEL_CHAINS): retry
    as today. On: a FallbackExceptionGroup means every provider already failed
    this request, so nothing is left; otherwise retry on the chain after the
    provider that served the last reply. With no reply at all (a timeout on
    the first request), that is the head of the chain the attempt ran on.
    """
    if not slot_on_chain_v2(slot):
        return AgentRetry(retry=True)
    if isinstance(exc, FallbackExceptionGroup):
        return AgentRetry(retry=False, failed="every provider")
    failed = last_host(messages)
    if failed is None and used is not None and used.models:
        failed = _host_of_cell(used.models[0])
    if failed is None:
        failed = last_host(None, slot)
    model = get_agent_model_after(slot, failed)
    return AgentRetry(retry=model is not None, model=model, failed=failed)


def _host_of_cell(cell: object) -> str | None:
    """The registry provider a chain cell calls, from its base URL."""
    url = str(getattr(cell, "base_url", "") or "").lower()
    for fragment, host in _HOST_OF_URL:
        if fragment in url:
            return host
    return None


def fired_model(messages: list | None) -> str | None:
    """Registry key of the cell that served the last reply in ``messages``
    (``result.all_messages()``), for truthful labels (plan §6)."""
    for message in reversed(messages or []):
        if isinstance(message, ModelResponse):
            return key_of_response(message)
    return None


def last_host(messages: list | None, slot: str | None = None) -> str | None:
    """The provider that served the last reply in a run's messages (pass
    ``capture_run_messages()``'s list, which survives an exception).

    With no reply at all (the first request stalled into a timeout), and a
    ``slot`` given, the slot's head provider: the request that never came back
    was on it.
    """
    for message in reversed(messages or []):
        if isinstance(message, ModelResponse):
            return host_of_response(message)
    if slot is None:
        return None
    try:
        return get_model_config(primary_model_of_slot(slot)).provider
    except Exception:
        return None


# =============================================================================
# COST ACCOUNTING
# =============================================================================
# Cost is tracked per resolved model. Prices live in the model_pricing table
# (migration 055) and are loaded into shared.pricing at FastAPI startup. The
# in-code model_registry remains the source of truth for cell config (provider,
# settings) but is no longer consulted for pricing.

# A deep_search sub-agent's role name (the ``agent`` field on inner_usage
# entries) → its primary model on the happy path. Mirrors AGENT_MODELS:
#   expander       → AGENT_MODELS["*_search_expander"]      = _BASETEN_V41_MEDIUM (V4.1, Baseten)
#   reranker       → AGENT_MODELS["*_search_reranker"]      = _RERANKER (qwen3.7-flash)
#   aggregator     → AGENT_MODELS["aggregator"]             = _WAFER_V41_MAX (V4.1, Wafer)
#   sector_picker  → AGENT_MODELS["sector_picker"]          = _FLASH (0731, OpenRouter)
# Unknown roles fall back to _DEFAULT_MODEL (a conservative tier_1 estimate; the
# router no longer runs on it — it's _WAFER_V41_DEFAULT now). When a FallbackModel cell other
# than the primary fires, the inner_usage entry's ``model`` field (when set by the
# caller) overrides this lookup.
_SUBAGENT_MODEL: dict[str, str] = {
    "expander":      _V41,
    # Legacy fallback only: BOTH rerankers now set an explicit per-slot ``model``
    # on their usage entries (via primary_model_of_slot), which wins over this
    # role lookup. Kept for entries emitted before that change.
    "reranker":      "qwen3.7-flash",
    "aggregator":    _WAFER_V41,
    "sector_picker": _OR_FLASH,
}

_DEFAULT_MODEL = "qwen3.7-plus"  # tier_1 qwen primary; used when no slot match


def model_of_subagent(agent: str) -> str:
    """Return the primary model a deep_search sub-agent role runs on."""
    return _SUBAGENT_MODEL.get(agent, _DEFAULT_MODEL)


def primary_model_of_slot(slot: str) -> str:
    """Return the registry key at the HEAD of ``slot``'s fallback chain.

    Per-SLOT, unlike :func:`model_of_subagent`, which is keyed by the coarser
    sub-agent ROLE. That distinction became load-bearing on 2026-08-31: both
    rerankers report ``agent="reranker"``, but `reg_compliance_reranker` now
    heads on qwen3.7-flash while `case_search_reranker` is still on the tier's
    qwen3.5-flash cell — so a single role→model entry must mis-price one of
    them. Callers that know their slot should set ``model`` on the usage entry
    from this, which takes precedence in ``usage_by_model``.
    """
    base = AGENT_MODELS[slot]
    if isinstance(base, FallbackModel):
        inner = getattr(base, "models", None) or []
        return getattr(inner[0], "model_name", "") if inner else _DEFAULT_MODEL
    return resolve_chain(base)[0]


def cost_usd(
    model_name: str | None,
    input_tokens: int,
    output_tokens: int,
    reasoning_tokens: int = 0,
    cached_tokens: int = 0,
) -> float:
    """USD cost of a single LLM call billed at ``model_name`` rates.

    ``reasoning_tokens`` is a SUBSET of ``output_tokens`` and is NOT billed
    on top. pydantic_ai maps the OpenAI-compatible ``completion_tokens``
    verbatim to ``output_tokens`` and copies
    ``completion_tokens_details.reasoning_tokens`` into
    ``usage.details['reasoning_tokens']`` (pydantic_ai/models/openai.py
    ``_map_usage``); every provider we route to (Alibaba DashScope qwen +
    deepseek, OpenRouter) reports completion_tokens INCLUDING reasoning —
    verified live: 0 of ~6.5k llm_calls rows have reasoning > output. The
    argument is kept for call-site compatibility / the informational
    ``tokens_reasoning`` column only. (Before 2026-09-26 this added reasoning
    to billable output — a ~1.7-1.85x output over-charge.)

    ``cached_tokens`` is a subset of ``input_tokens``; when prompt caching is
    active the cached portion bills at the model's ``cached_input_price_per_1m``
    (or input × 0.1 when that column is NULL — see
    shared.pricing.cached_input_rate).

    Returns 0.0 when the model is unknown to the pricing registry.
    """
    del reasoning_tokens  # informational only — already inside output_tokens
    price = pricing.get_price(model_name) if model_name else None
    if price is None and model_name:
        # Provider echo name (e.g. "deepseek-v4-flash-0731") → registry key row.
        key = registry_key_for(model_name)
        if key and key != model_name:
            price = pricing.get_price(key)
    if price is None:
        return 0.0
    cached = max(int(cached_tokens or 0), 0)
    billable_in = max(int(input_tokens or 0) - cached, 0)
    billable_out = int(output_tokens or 0)
    cached_rate = pricing.cached_input_rate(price)
    return (
        billable_in * price.input_per_1m
        + cached * cached_rate
        + billable_out * price.output_per_1m
    ) / 1_000_000


def usage_by_model(inner_usage: list[dict] | None) -> dict[str, dict[str, int]]:
    """Fold pydantic_ai usage entries into per-model token totals.

    Each entry should carry ``agent`` (sub-agent role) and may carry ``model``
    (the actually-fired model from FallbackModel); falls back to the role's
    primary model when ``model`` is absent. Returns ``{model_name: {"input":
    int, "output": int, "reasoning": int, "cached": int}}`` — the shape stored
    under ``per_phase_stats[phase]["per_model"]``.
    """
    out: dict[str, dict[str, int]] = {}
    for u in inner_usage or []:
        if not isinstance(u, dict):
            continue
        model = str(u.get("model") or "").strip() or model_of_subagent(
            str(u.get("agent", ""))
        )
        slot = out.setdefault(
            model, {"input": 0, "output": 0, "reasoning": 0, "cached": 0}
        )
        slot["input"] += int(u.get("input_tokens", 0) or 0)
        slot["output"] += int(u.get("output_tokens", 0) or 0)
        slot["cached"] += int(u.get("cached_tokens", 0) or 0)
        details = u.get("details") or {}
        slot["reasoning"] += int(details.get("reasoning_tokens", 0) or 0)
    return out


def estimate_run_cost(
    per_phase_stats: dict | None,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    tokens_reasoning: int | None = None,
    tokens_cached: int | None = None,
    model_used: str | None = None,
) -> tuple[float, int]:
    """Return ``(cost_usd, reasoning_tokens_total)`` for one agent run.

    Prefers a per-model breakdown — multi-model runs (deep_search phases, the
    new memory analyzers) carry ``per_model`` dicts under ``per_phase_stats``.
    Falls back to flat ``model_used`` pricing on the aggregate token counts for
    single-model agents (writer, memory, router). Never raises; returns
    ``(0.0, 0)`` on malformed input or when the model is unknown.
    """
    try:
        total_cost = 0.0
        total_reasoning = 0
        found = False
        for phase in (per_phase_stats or {}).values():
            if not isinstance(phase, dict):
                continue
            per_model = phase.get("per_model")
            if not isinstance(per_model, dict):
                continue
            found = True
            for model_name, toks in per_model.items():
                if not isinstance(toks, dict):
                    continue
                r = int(toks.get("reasoning", 0) or 0)
                total_reasoning += r
                total_cost += cost_usd(
                    str(model_name),
                    int(toks.get("input", 0) or 0),
                    int(toks.get("output", 0) or 0),
                    r,
                    int(toks.get("cached", 0) or 0),
                )
        if found:
            return round(total_cost, 6), total_reasoning
        # Single-model agent: bill aggregate tokens at model_used.
        r = int(tokens_reasoning or 0)
        cost = cost_usd(
            model_used,
            int(tokens_in or 0),
            int(tokens_out or 0),
            r,
            int(tokens_cached or 0),
        )
        return round(cost, 6), r
    except Exception:
        return 0.0, 0
