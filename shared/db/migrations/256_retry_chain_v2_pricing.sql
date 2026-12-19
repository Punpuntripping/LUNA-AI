-- Migration 256: price rows for the retry chain's new provider cells (LLM_CHAIN_V2).
--
-- 2026-12-19: a retry keeps the SAME model and walks providers
-- (.claude/plans/llm_retry_same_model_next_provider.md §1). Two models get
-- cells they never had, keyed by their agents/model_registry.py keys:
--
--   or-deepseek-v4.1-flash-1017       OpenRouter  deepseek/deepseek-v4.1-flash-1017
--       0.10 / 0.40 / 0.002 (openrouter.ai/api/v1/models, 2026-12-19, lowest
--       endpoint; the endpoint that serves a call can bill more)
--   alibaba-deepseek-v4.1-flash-1017  Alibaba     deepseek-v4.1-flash-1017
--       0.30 / 1.20 / 0.006: the BUSY-hour rate (idle is 0.15 / 0.60 / 0.003),
--       kept high so the ledger never under-counts
--   or-deepseek-v4-flash-0731         OpenRouter  deepseek/deepseek-v4-flash-0731
--       0.06 / 0.18 / 0.015 (openrouter.ai/api/v1/models, 2026-12-19)
--
-- Users are never charged for a reply the chain rejected: those rows go in
-- with cost_usd = 0 and outcome 'rejected' (agents/utils/agent_models.py).
-- These rows price the attempts that ANSWER.
--
-- Additive + idempotent. Dependencies: 055 (model_pricing), 169 (provider).

INSERT INTO public.model_pricing
    (model_name, provider, prompt_price_per_1m, completion_price_per_1m, cached_input_price_per_1m, is_active)
VALUES
    ('or-deepseek-v4.1-flash-1017', 'openrouter', 0.10, 0.40, 0.002, true),
    ('alibaba-deepseek-v4.1-flash-1017', 'alibaba', 0.30, 1.20, 0.006, true),
    ('or-deepseek-v4-flash-0731', 'openrouter', 0.06, 0.18, 0.015, true)
ON CONFLICT (model_name) DO NOTHING;
