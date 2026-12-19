-- ============================================================================
-- Migration 255 — a web plan bought during an App Store / Google Play plan
--                 starts when the app plan ends
--
-- Source: owner 2026-12-19. An app (store) subscriber may buy on the web —
-- mostly a yearly plan — ONCE they have turned off the store renewal
-- themselves. Nothing is refunded: the web plan waits and starts when the app
-- plan ends. If they turn the store renewal back on after paying, the web plan
-- still starts on the promised date and they get a push saying they are
-- paying twice.
--
-- One column, stamped at checkout and never rewritten:
--   payment_transactions.deferred_until — the promised start, i.e. the store
--   plan's expires_at when the checkout was priced. NULL on every other row,
--   so every existing INSERT and read is unchanged.
--
-- State of such a payment: paid + fulfilled_at NULL + deferred_until set =
-- "money in, plan waiting". grant_plan is NOT edited: the backend's activation
-- job (payment_service.activate_due_deferred_payments, every 5 minutes) calls
-- it at deferred_until (or as soon as the app plan has ended earlier), exactly
-- as the paid path calls it. 119's idx_payment_paid_unfulfilled already
-- covers the job's query (paid + unfulfilled is a handful of rows).
--
-- Access: payment_transactions keeps its RLS and grants; the backend reads and
-- writes it with the service role only.
--
-- APPLY BEFORE the backend that selects the column (payment_service
-- _TXN_COLUMNS): selecting it first 42703s checkout, /history, verify and
-- refund.
-- IDEMPOTENT. ROLLBACK: ALTER TABLE public.payment_transactions
--   DROP COLUMN deferred_until;  (only once no backend selects it)
-- ============================================================================

BEGIN;

ALTER TABLE public.payment_transactions
    ADD COLUMN IF NOT EXISTS deferred_until timestamptz;

COMMENT ON COLUMN public.payment_transactions.deferred_until IS
    '255: a web purchase made while an App Store / Google Play plan was still '
    'running (its renewal already turned off). The plan this payment buys '
    'starts here, the store plan''s expires_at as quoted at checkout, or '
    'earlier if the store plan ends first; paid + fulfilled_at NULL until '
    'then. Never refunded for the overlap (owner 2026-12-19). NULL on every '
    'other row.';

COMMIT;
