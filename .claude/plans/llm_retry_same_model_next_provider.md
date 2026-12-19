# LLM retries: same model, next provider

**Status:** Hotfix (§3 changes 1-2) owner-approved 2026-12-18 and built: 60k reply cap on every DeepSeek cell + Baseten thinking 45k. **Shipped:** `202050e` on master, Railway deployment `8d346b3d` live 2026-12-18 22:14 UTC.
**Main fix BUILT 2026-12-19** (owner: "u didn't build the retry fix?"), branch `feat/llm-chain-v2`, worktree `C:\Programming\LUNA_AI_chain_v2`, off 202050e, behind `LLM_CHAIN_V2` (default **off**). NOT merged, NOT deployed, migration 256 NOT applied.
- §1: `MODEL_CHAINS` (V4.1: Wafer → Baseten → OR → Alibaba; 0731: Baseten → OR `deepseek/deepseek-v4-flash-0731` → Alibaba; no Wafer 0731 cell, Wafer only has "0731-Fast"). New registry keys `or-deepseek-v4.1-flash-1017`, `alibaba-deepseek-v4.1-flash-1017`, `or-deepseek-v4-flash-0731`; price rows in migration 256. Heads stay where the policy puts them, so the `_BASETEN_V41_*` slots stay Baseten-first (D6 not reconfirmed). Rerankers/Qwen/form_drafter: today's chain, untouched (D2).
- §2: `_reply_check` response handler (length/content_filter/error/empty → next cell). §4: `max_retries=0` on every v2 cell (connect timeout was already 5 s in pydantic-ai 1.94). OpenRouter cells send `provider.require_parameters` + thinking on.
- §5: `plan_agent_retry` / `get_agent_model_after`: aggregator, writer, angle_mapper, segmenter, citation_pins (through `run_completion_search(model=)`, owner "build it" 12-19). FallbackExceptionGroup or no provider left → no retry. Helper-frame `max_attempts` left as is on purpose: a helper re-run happens on a LATER consumer/turn, not immediately, and each helper run already walks the providers inside itself. Reranker exempt (D2).
- §6: aggregator + writer return the fired registry key as the label (v2 only). §7: rejected replies → `llm_calls` row, outcome `rejected`, `cost_usd=0`, subtype `fallback_rejected:<reason>`, agent = slot, agent_family NULL. Raised runs (12-19): `record_failed_run` → outcome `error`, subtype `failed_run`, `cost_usd=0`, from `run_tracked` (v2 slots, caller didn't pass `usage`), the aggregator attempt and both writer attempts. angle_mapper/segmenter already billed failed attempts before v2 (unchanged).
- Tests: `agents/tests/test_llm_chain_v2.py` (54) on pydantic-ai 1.94. Live (12-19, prod keys in-process): every cell of aggregator/router/planner_decider v2 chains answered, OR + Alibaba structured output OK, forced 4-token cut on Wafer → "rejected → next provider" → Baseten answered.
**Date:** 2026-12-18 · **Prod:** `origin/master` 54a4149 · **pydantic-ai in prod:** 1.94.0 (`backend/requirements.lock`)
**Inputs:** incident trace (convo `bd428eaf`), the retry inventory across all agents (read from the prod snapshot), the Wafer 60k probe (§3).

---

## Why

On 2026-12-18 at 16:04 a brand-new user's first message ran a deep search. Retrieval succeeded. Then the aggregator (DeepSeek V4.1 Flash on Wafer, `reasoning_effort=max`, **no `max_tokens`**) thought until it hit Wafer's default output ceiling and returned `finish_reason=length` with no content. pydantic-ai raised `UnexpectedModelBehavior: Model token limit (provider default) exceeded…`.

**Wafer's default is 8,192, not ~33k.** Probes on 2026-12-18 (17:58-18:20 UTC):
- No `max_tokens` sent: `length` at **exactly 8,192 completion tokens** in 4 of 4 runs (stream, non-stream, re-run, with tools). Wafer's docs claim min(65,536, half context).
- The default varies by Wafer backend: prod aggregator calls got 20-33k uncapped as late as 16:04 UTC. That makes this intermittent, which matches 5 failures out of ~16 attempts today.
- The aggregator thinks 11-29k tokens, so an 8,192 backend kills it every time.
- Timing fits: Wafer produced 60k tokens in 226 s (~265 tok/s), so 8,192 takes ~31 s plus prompt time. The failed attempts took 37 s and 46 s.
- Not checked: the failed spans' own `completion_tokens` (no Logfire access in that session).

- The "retry", logged as `prompt_1 / gemini-3-flash`, re-ran the **same Wafer model at the same max effort** and failed the same way.
- Baseten was never tried: FallbackModel only advances on HTTP errors.
- The user got «لم يكتمل تقنيًا … غير كافية لإصدار بطاقة جديدة».

Same failure since the 12-17 deploy: the aggregator's primary attempt failed 5×, and the writer failed on both attempts 2×.

## The owner's rule

1. **A retry never changes model.** No Gemini, no Qwen, no V4 0731 standing in for V4.1.
2. **A retry never re-hits the provider that just failed.** It walks the same model across providers: **Wafer → Baseten → OpenRouter → Alibaba**.
3. **Logs, ledger and metadata name the model and provider that actually answered.**

## What's wrong today (prod 54a4149)

| # | Problem | Where |
|---|---|---|
| P1 | Chains change model mid-chain. V4.1 slots go W41 → B41 → **Alibaba V4 0731 → OpenRouter V4**. The order is also Alibaba before OpenRouter. | `agents/utils/agent_models.py:98-136` (`resolve_chain`, `_CROSS_PROVIDER_FALLBACK`, `_OTHER_FAMILY`) |
| P2 | The registry has V4.1 **only on Wafer and Baseten**. Both other providers do serve it: OpenRouter `deepseek/deepseek-v4.1-flash-1017`, Alibaba `deepseek-v4.1-flash-1017` (live key accepted, 2026-12-18 probe). The entries are just missing. | `agents/model_registry.py:784-807` |
| P2b | **Prod `OPENROUTER_API_KEY` is dead:** 401 "User not found"; the Railway value equals the stale local one. Every chain's OpenRouter cell fails today. `OPENROUTER_RERANKER_API_KEY` works. | Railway `luna-backend` vars |
| P3 | FallbackModel built with the default `fallback_on=(ModelAPIError,)`. A cut-off or empty reply never moves to the next provider. | `agent_models.py:238` |
| P4 | No per-request `max_tokens` on any cell, so each provider's default applies. Only 5 agents set one: planners and angle_mapper 65,536, segmenter 200,000, anon_ask 700. | `model_registry.py` `create_model` (does not pass `ModelConfig.max_tokens`); agent files |
| P5 | OpenAI SDK default `max_retries=2`: a 429/5xx/timeout re-hits the **same provider** twice before the chain moves. HTTP timeout is 600 s, so a stalled Wafer call can hold the turn until the 900 s turn timeout. Only `convo_memory_writer` and `search_assessor` set `max_retries=0`. | every cell; `config.py:185-197` flags it as not built |
| P6 | Agent-level retries rebuild the same chain from cell 0, i.e. **Wafer again**: aggregator (`runner.py:539-561`), writer (`writer/runner.py:297-316`), reg reranker ×3 (`reranker.py:597-608`), angle_mapper ×2 (`runner.py:288-330`), segmenter ×2 (`runner.py:291-336`), citation_pins ×2 (`agent_step.py:386-401`), helper frame `max_attempts` (`helpers/spec.py:109`, `registry.py:257,390,479`). | listed |
| P7 | Fake model labels. `gemini-3-flash` / `qwen3.6-plus` are provenance strings that select nothing. They leak into logs, SSE `done.usage.model` (`orchestrator.py:2375`), aggregator `metadata.model_used` (`artifact_builder.py:104`), writer item metadata (`publisher.py:484`) and the Logfire span (`deep_search_v4/orchestrator.py:1078`). Env vars `LUNA_AGG_*_MODEL` / `LUNA_WRITER_*_MODEL` change only labels. | `aggregator/deps.py`, `writer/runner.py` |
| P8 | Failed attempts are not in `llm_calls`. `run_tracked` / `record_run` write on success only (`tracking.py:503-528, 597-620`), and aggregator accrual happens on success only (`runner.py:492`). Wafer bills them; the ledger doesn't show them. | listed |
| P9 | Output-validation retries (`output_retries`, 2-4 per agent) each start a fresh `FallbackModel.request()` at cell 0, i.e. Wafer. | pydantic-ai behaviour |

Verified facts this plan relies on:
- **Nothing in prod streams.** Every model call is `agent.run` / `run_tracked`; `attachment_agent` uses `agent.iter` without streaming (grep for `run_stream|request_stream|stream_text` → 0 hits).
- **pydantic-ai 1.94 `FallbackModel` accepts response handlers** `(r: ModelResponse) -> bool` and applies them in `request()` (`models/fallback.py:213-243`). It does not apply them in `request_stream()`, which doesn't matter here. Rejected replies are dropped, and so is their usage.

---

## Design

### 1. One chain per model, in the owner's order (fixes P1, P2)

Replace the tier/family matrix in `resolve_chain` with explicit per-model provider lists:

```python
MODEL_CHAINS = {
    # V4.1 Flash 1017. All four hosts serve it (2026-12-18 probe).
    "deepseek-v4.1-flash": [
        "wafer-deepseek-v4.1-flash-1017",      # DeepSeek-V4.1-Flash-1017 @ pass.wafer.ai
        "baseten-deepseek-v4.1-flash-1017",    # deepseek-ai/DeepSeek-V4.1-Flash-1017
        "or-deepseek-v4.1-flash-1017",         # NEW entry: deepseek/deepseek-v4.1-flash-1017
        "alibaba-deepseek-v4.1-flash-1017",    # NEW entry: deepseek-v4.1-flash-1017 (global workspace)
    ],
    # V4 Flash 0731 (the FLASH* slots). Check whether Wafer serves 0731 before adding a Wafer cell.
    "deepseek-v4-flash-0731": ["baseten-deepseek-v4-flash-0731", "or-deepseek-v4-flash", "deepseek-v4-flash"],
}
```

- OpenRouter `deepseek/deepseek-v4-flash` has no version in its id, so which revision it serves is unknown. Pin the provider route or accept that.
- OpenRouter's smallest V4.1 endpoint cap is 65,536 (above 60k). V4 endpoints run 131,072-943,718. Set `provider.require_parameters=true` so a request never routes to an endpoint that ignores the cap.

- Each `ModelPolicy` names a **model** (not tier + family + head + backup). Reasoning level stays per policy.
- Remove the cross-family cells (`_OTHER_FAMILY`) and the "net" model swap (`_CROSS_PROVIDER_FALLBACK`).
- A cell whose key is missing is still skipped, as today (`_OPTIONAL_PROVIDERS`). Extend that to OpenRouter/Alibaba so a dead key drops the cell instead of crashing.
- Add the missing V4.1 registry entries for OpenRouter and Alibaba **only if those providers serve V4.1** (§3 table; decision D1).
- `_BASETEN_V41_*` policies (Baseten head, used by both expanders and both planners) are a deliberate head swap made 2026-12-03 (910650a) because **Wafer's V4.1 serving corrupted output**: runaway case sub-queries on 20/63 Wafer calls vs 0/64 Baseten, foreign-script/markup leaks Wafer-only (memory `project_case_expander_runaway_subqueries`). It was NOT a 429 fix (an earlier draft of this plan said so; wrong). Owner said Wafer-first (D6), pending reconfirmation given that history.

### 2. Fall back on bad replies, not just HTTP errors (fixes P3, the incident)

In `build_fallback_model` (`agent_models.py:238`):

```python
def _reject_cut_or_empty(response: ModelResponse) -> bool:   # type hint MUST be ModelResponse (runtime-resolved)
    if response.finish_reason in ("length", "content_filter", "error"):
        _ledger_rejected(response)          # §7, tokens of the rejected reply
        return True
    if not response.tool_calls and not (response.text or "").strip():
        _ledger_rejected(response)
        return True
    return False

FallbackModel(*models, fallback_on=[ModelAPIError, _reject_cut_or_empty])
```

- A Wafer cut-off then goes straight to Baseten **inside the same `agent.run`**. No agent-level code is needed for this case.
- Applies to every agent at once, because nothing streams.
- Unit tests with `FunctionModel` cells: length → next cell; empty → next cell; valid tool-call output → accepted; all rejected → `FallbackExceptionGroup`.

### 3. Raise the output cap to 60k on every cell (fixes P4)

**Probed 2026-12-18:** 60k works on all four hosts. Scripts and raw JSON are in the session scratchpad `wafer_probe/`; spend ≈ $0.27.

| Host | Model id | Max output | 60k request | Notes |
|---|---|---|---|---|
| Wafer | `DeepSeek-V4.1-Flash-1017` | `null` (context-bound, 1,048,576) | ✅ stopped at exactly 60,000 | Uncapped default = **8,192** on some backends. No reasoning sub-budget: thinking counts toward the cap. If both names are sent, `max_tokens` wins. |
| Baseten | `deepseek-ai/DeepSeek-V4.1-Flash-1017` | 262,144 | ✅ stopped at exactly 60,000 | Has `reasoning.max_tokens` (default = 75% of the request's max output). |
| Alibaba | `deepseek-v4.1-flash-1017` (and `deepseek-v4-flash-0731`) | V4.1: 393,216 | ✅ accepted | Doesn't validate the cap (2,000,000 → 200). **Long run on 0731 spent all 60,000 on thinking, empty answer.** |
| OpenRouter | `deepseek/deepseek-v4.1-flash-1017` | smallest endpoint 65,536 | ✅ with the reranker key | **Prod key dead (P2b).** |

**On the wire:** pydantic-ai 1.94 sends `ModelSettings(max_tokens=N)` as `max_completion_tokens=N` (`models/openai.py:932`; OpenRouterModel inherits it). All four hosts honor it.

**Changes:**
1. `_reasoning_settings` (`agent_models.py:154-215`) adds top-level `"max_tokens": 60_000` to **every** cell's settings dict, not inside `extra_body`. It's a chain-level cap, one number for every agent.
2. Baseten: lower `_BASETEN_REASONING_CEILING` (`agent_models.py:151`) **from 60,000 to 45,000**. At 60k it equals the total cap, so thinking could use everything and leave no answer. Prod answers need ~4-13k after thinking.
3. Wafer and Alibaba have no thinking sub-budget, so thinking can still eat the whole 60k (seen on Alibaba). §2's response handler catches that and moves to the next host.
4. Agent overrides still win (shallow merge):
   - Keep `anon_ask` 700.
   - Drop the 65,536 overrides (`planner/agent.py:244`, `extended/planner.py:156`, `angle_mapper/agent.py:68`) in favour of the chain cap.
   - Segmenter 200,000: its chain is all ≥262k-capable hosts, so it can stay (D5).
5. Run-level cap: `OUTPUT_TOKENS_CAP` = 100k. One 60k reply plus one output-validation retry (pydantic-ai re-prompt) can trip `UsageLimitExceeded`. Rejected replies inside FallbackModel do **not** count toward run usage, so §2 fallbacks are safe. Only same-run validation retries can stack. Keep 100k and accept it; the writer already refuses to retry on `UsageLimitExceeded`.

**Hotfix option:** change 1 + change 2 alone (≈5 lines in `agent_models.py`) stop the 8,192 cut-offs today, before the rest of the plan. Low risk: every host accepts the value.

### 4. No same-provider SDK retries (fixes P5)

- Build every cell's OpenAI client with `max_retries=0`. A 429/5xx/timeout then moves to the next provider immediately.
- Request timeouts: set a connect timeout (10 s) everywhere. Read timeouts per slot only where the run length is known (decision D4). Never globally: extended_merger legitimately runs 5-18 min.

### 5. Agent-level retries resume at the next provider (fixes P6, P9)

- New: `get_agent_model(slot, after_provider: str | None = None)` returns the chain starting **after** that provider. The failed provider comes from the exception (`FallbackExceptionGroup` members / `ModelAPIError.model_name`) or from the last `ModelResponse.provider_name`.
- Each agent-level retry passes it. If nothing is left after it, don't retry; degrade as today.
- Call sites:
  - aggregator `_run_single_shot` (C1). Also delete the dead DCR fallback (`runner.py:426-437`; `enable_dcr` is never set in prod).
  - writer `writer/runner.py:297-316` (C2). Keep the `UsageLimitExceeded` no-retry guard.
  - reg reranker ×3 `reranker.py:597-608`: the Qwen/LLM path only (decider path → D2).
  - angle_mapper ×2, segmenter ×2, citation_pins ×2, helper frame `max_attempts`: attempt *n* starts after the provider that served attempt *n−1*.
- With §2 in place, cut-off/empty replies never reach these retries. They only see what the chain can't: output-validation exhaustion, timeouts, our own validators.
- Output-validation retries inside one run (P9) → decision D3.

### 6. Truthful labels (fixes P7)

- Delete `primary_model` / `fallback_model` label plumbing in `aggregator/deps.py` and `writer/runner.py`, plus `max_retries_primary` (unused). Retire the `LUNA_AGG_*_MODEL` / `LUNA_WRITER_*_MODEL` env vars.
- Everything that shows a model (SSE `done.usage.model`, `metadata.model_used`, Logfire span attrs, log lines) uses the **fired** `ModelResponse.model_name` + `provider_name`.
- Log line on fallback: `"<agent>: <model> on <provider> rejected (<reason>) → <next provider>"`.

### 7. Failed attempts in the ledger (fixes P8)

- **Rejected replies:** the §2 handler writes their usage to a contextvar sink. Use `agents/utils/usage_sink.py` if it fits, or add one. `run_tracked` / `record_run` / `_accrue_agg_usage` drain it into rows with `outcome='rejected'` and the real provider.
- **Raised runs:** pass a shared `RunUsage()` into `agent.run(usage=…)` (the pattern `angle_mapper` already uses) and write a row with `outcome='error'` on failure.
- Quota/points SQL: check that new outcome values are counted or excluded on purpose (failed attempts should not cost the user points). See `get_user_quota_state`.

### Also found (same blast radius, not retries)

- Aggregator runs have **no `usage_limits`**: `AGGREGATOR_LIMITS` (`aggregator/agent.py:46`) is never passed (`runner.py:491,609,636,650,665`).
- Reranker agent-level `extra_body` replaces each cell's `extra_body` (shallow merge). The Qwen-only `thinking_budget=15000` is sent to the DeepSeek cells (`reranker.py:144`, `case_search/reranker.py:103`).
- Wafer also stalled once in the probe: ~2.2k tokens, then the server closed at 620 s with no finish_reason. That is the P5 risk in practice (600 s SDK timeout × 2 same-host retries).
- Dead code: `item_analyzer`, `reg_compliance_aggregator`, `case_search_aggregator` slots; the DCR path.

---

## Decisions for the owner

| # | Question | Recommendation |
|---|---|---|
| D1 | **12-19: new key from owner, validated, set on `luna-backend` with skip_deploys (live at next deploy). It has a $1/day spend limit**: fine as a last-resort net; if OpenRouter becomes step 3 (before Alibaba), an outage day could exhaust it (then 402 → Alibaba). ~~Do OpenRouter/Alibaba serve V4.1?~~ **Resolved: yes** (§1). New blocker: **prod `OPENROUTER_API_KEY` is dead.** Mint a new key on Railway `luna-backend` (shared with `dashboard-api`), or point the chain's OpenRouter cell at `OPENROUTER_RERANKER_API_KEY` (has a $50/week cap). | Mint a new key. Keep the reranker key's budget separate. |
| D2 | Rerankers run **d1-ultra → jev-1.14 → qwen3.7-flash → DeepSeek 0731** (OpenRouter Decisions API, owner-designed 10-25). That is a model switch by design. Exempt it, or apply the rule? | Exempt the decider → Qwen step (it was A/B tested); apply the rule *inside* the Qwen chain (Qwen on Alibaba → Qwen on OpenRouter), and drop the DeepSeek cell. |
| D3 | Output-validation retries (the model's JSON failed validation; pydantic-ai re-prompts with the error): same provider, or next provider? | Same provider. It's a correction turn with feedback, not an outage. Moving providers mid-run needs a custom sticky/rotating FallbackModel; not worth it now. |
| D4 | Per-slot read timeouts? | Only for short slots with known runtimes (router, sector_picker, expanders, rerankers, summarizer); none for aggregator/writer/merger. |
| D5 | Segmenter asks for 200,000 output tokens. Keep, or use the 60k chain cap? | Keep. Its hosts accept ≥262k; the segmenter legitimately writes long maps. |
| D7 | Ship the §3 hotfix (60k cap + Baseten thinking 45k) **now**, ahead of the rest? | **Owner 12-18: yes → built.** Cap on DeepSeek cells only (`_cell_settings`); Qwen cells untouched (not probed). Live check with pydantic-ai 1.94: Wafer/Baseten V4.1, Baseten 0731, Alibaba 0731 all sent `max_completion_tokens: 60000` and answered `stop`. |
| D6 result | — | **Replay 12-19:** case expander on Wafer still runs away (5–7 bad of 96, sub-queries up to 50,095 chars, loops, leaked tool chatter) vs Baseten 0/96; reg expander clean on both (0/48), Wafer ~8 s slower median. Planners not tested. **Kept Baseten-first** for all four `_BASETEN_V41_*` slots under v2. |
| D6 | Expanders/planners use a **Baseten head** today (moved off Wafer 12-03 for output corruption, see §1). Under the rule: Wafer first like everyone, or keep Baseten first? | **Owner 12-18: Wafer first ("yep")**, but given before the corruption history was on the table: reconfirm before building. A replay of the 12-03 expander test on Wafer today would show whether the corruption is gone. |
| D2 owner | — | **Owner 12-18: rerankers keep their own chain (decider → qwen3.7-flash), then the Alibaba model.** Read as: exempt from the rule; last fallback stays on Alibaba. |
| D3 owner | — | **Owner 12-18: Claude's call → same provider** (recommendation above). |

## Rollout

1. **Flag:** `LLM_CHAIN_V2` (default off). Off means today's `resolve_chain` and no `fallback_on`. One env var to roll back.
2. **Build order:**
   - **0. Hotfix (D7):** §3 changes 1-2 only, no flag. Deploy at a quiet hour.
   - Then, behind the flag: §1 + §2 + §4 (`agent_models.py` + registry; needs the new OpenRouter key) → §6 labels → §5 agent retries → §7 ledger.
3. **Tests:** FunctionModel unit tests for chain order, rejection, label, `after_provider`; existing aggregator/writer suites; a live probe per provider cell (tiny prompt, `max_tokens=60000`).
4. **Deploy** at a quiet hour: any master push kills in-flight searches. Flip the flag on, then watch.
5. **Verify (24 h):**
   - Railway log search `Model token limit` → only "rejected → next provider" lines, no `fallback also failed`.
   - `llm_calls` rows with `outcome='rejected'` exist and the next row is the same model on Baseten.
   - Aggregator/writer failure count vs the 12-18 baseline (5 + 2).

## Files expected to change

`agents/utils/agent_models.py`, `agents/model_registry.py`, `agents/deep_search_v4/aggregator/{runner,deps,agent,artifact_builder}.py`, `agents/deep_search_v4/orchestrator.py`, `agents/orchestrator.py`, `agents/writer/{runner,publisher}.py`, `agents/deep_search_v4/reg_compliance_search/reranker.py`, `agents/deep_search_v4/case_search/reranker.py`, `agents/angle_mapper/runner.py`, `agents/attachment_segmenter/runner.py`, `agents/citation_pins/agent_step.py`, `agents/helpers/{spec,registry}.py`, `agents/utils/tracking.py`, `agents/utils/usage_sink.py`, `shared/config.py`. Paths are from the prod snapshot; confirm against master before editing (the local working tree is a stale branch).
