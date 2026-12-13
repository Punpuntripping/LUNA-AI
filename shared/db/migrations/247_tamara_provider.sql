-- Migration 247: Tamara (buy now, pay later) as a payment provider — YEARLY only.
--
-- .claude/plans/tamara_bnpl.md. Owner 2026-12-12: Tamara is offered beside the
-- card form on yearly checkouts. A Tamara payment is OURS exactly like a
-- Moyasar one — receipt number, grant, extra usage, refund — so the three
-- places in the database that say "only moyasar is ours" learn 'tamara':
--
--   1. payment_transactions_provider_check (194) admits 'tamara'.
--   2. assign_payment_receipt_no (114/194) numbers a paid Tamara row too: we
--      are the seller, Tamara is how the customer pays us. Still ONLY on
--      status = 'paid', so _expire_open_checkouts' "no receipt number spent on
--      a superseded quote" reasoning is untouched.
--   3. grant_extra_usage_for_payment (240/244) grants «الاستخدام الإضافي» to a
--      new yearly subscription paid through Tamara as well. Body = the LIVE
--      244 function (read 2026-12-12, prosrc md5 02cc380c55763a7777cdd40a10293338)
--      with that one condition changed.
--
-- Nothing else names a provider: grant_plan, revoke_plan_grant,
-- stamp_payment_prior_snapshot, yearly_checkout_price and
-- yearly_full_refund_available are provider-agnostic (checked live), and the
-- renewal indexes (uniq_payment_renewal_period*) stay Moyasar-only on purpose —
-- a Tamara term is never renewed on a card.
--
-- Order: apply BEFORE the backend deploy that can write provider = 'tamara'
-- (the CHECK would 23514 the first Tamara checkout otherwise). Harmless ahead
-- of it: no row says 'tamara' until that deploy.
--
-- Rollback (only with no 'tamara' rows): restore 194's CHECK list, 194's
-- receipt trigger body (COALESCE(NEW.provider, 'moyasar') = 'moyasar'), and
-- 244's grant_extra_usage_for_payment.

BEGIN;

-- 1 ── the provider CHECK ────────────────────────────────────────────────────
ALTER TABLE public.payment_transactions
    DROP CONSTRAINT IF EXISTS payment_transactions_provider_check;
ALTER TABLE public.payment_transactions
    ADD CONSTRAINT payment_transactions_provider_check
    CHECK (provider IS NULL OR provider IN ('moyasar', 'apple', 'google', 'test_store', 'tamara'));

COMMENT ON COLUMN public.payment_transactions.provider IS
    'Who took the money: moyasar (web card) | tamara (web, buy now pay later — '
    'yearly only, 247) | apple | google | test_store (194: the RevenueCat Test '
    'Store, never real money). moyasar and tamara rows are OURS: receipts, VAT '
    'bookkeeping, refunds (each through its own provider). Only moyasar rows '
    'renew on a stored card. The stores own all of that for their rows.';

-- 2 ── receipt numbers ───────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION public.assign_payment_receipt_no()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
BEGIN
    IF NEW.status = 'paid'
       AND NEW.receipt_no IS NULL
       AND COALESCE(NEW.provider, 'moyasar') IN ('moyasar', 'tamara') THEN
        NEW.receipt_no := nextval('public.payment_receipt_no_seq');
    END IF;
    RETURN NEW;
END;
$function$;

-- 3 ── extra usage for a Tamara-paid yearly subscription ─────────────────────
CREATE OR REPLACE FUNCTION public.grant_extra_usage_for_payment(p_payment_id uuid)
RETURNS numeric
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
-- Returns the points granted for this payment (0 = not applicable). Idempotent:
-- a second call returns the first call's points and inserts nothing.
DECLARE
    v_pay      RECORD;
    v_existing numeric;
    v_amount   numeric;
    v_have     numeric;
    v_points   numeric;
BEGIN
    SELECT t.payment_id, t.user_id, t.plan_id, t.status, t.billing_term,
           t.initiated_by, t.provider
      INTO v_pay
      FROM public.payment_transactions t
     WHERE t.payment_id = p_payment_id;
    IF NOT FOUND THEN
        RETURN 0;
    END IF;

    SELECT g.points INTO v_existing
      FROM public.extra_usage_grants g WHERE g.payment_id = p_payment_id;
    IF FOUND THEN
        RETURN v_existing;
    END IF;

    -- Only a NEW yearly subscription paid on the web — by card (moyasar) or
    -- through Tamara (247). Renewals grant nothing; yearly is web-only.
    IF v_pay.user_id IS NULL
       OR v_pay.status IS DISTINCT FROM 'paid'
       OR v_pay.billing_term IS DISTINCT FROM 'yearly'
       OR v_pay.initiated_by IS DISTINCT FROM 'user'
       OR v_pay.provider IS NULL
       OR v_pay.provider NOT IN ('moyasar', 'tamara') THEN
        RETURN 0;
    END IF;

    -- Serialise per user (the same row grant_plan locks), then re-check.
    PERFORM 1 FROM public.user_subscriptions s WHERE s.user_id = v_pay.user_id FOR UPDATE;
    SELECT g.points INTO v_existing
      FROM public.extra_usage_grants g WHERE g.payment_id = p_payment_id;
    IF FOUND THEN
        RETURN v_existing;
    END IF;

    -- (244) the weekly limit itself: pro 100, pro_plus 250, max 500.
    SELECT floor(p.points_weekly) INTO v_amount
      FROM public.plans p WHERE p.plan_id = v_pay.plan_id;
    IF v_amount IS NULL OR v_amount <= 0 THEN
        RETURN 0;
    END IF;

    -- Top up to the plan's amount: what the user still holds from earlier
    -- yearly-subscription grants counts toward it (an upgrade Pro → Max with
    -- 60 left grants 440, so the balance reads 500).
    SELECT COALESCE(SUM(b.remaining), 0) INTO v_have
      FROM public.extra_usage_grant_balances(v_pay.user_id) b
     WHERE b.source = 'yearly_subscription'
       AND b.granted_at <= now()
       AND b.expires_at > now();

    v_points := v_amount - v_have;
    IF v_points <= 0 THEN
        RETURN 0;
    END IF;

    INSERT INTO public.extra_usage_grants
        (user_id, points, source, plan_id, payment_id, granted_at, expires_at)
    VALUES
        (v_pay.user_id, v_points, 'yearly_subscription', v_pay.plan_id, p_payment_id,
         now(), now() + interval '365 days');

    RETURN round(v_points, 2);
END;
$function$;

COMMIT;

-- ── verify ──────────────────────────────────────────────────────────────────
-- SELECT pg_get_constraintdef(oid) FROM pg_constraint
--  WHERE conname = 'payment_transactions_provider_check';          -- lists 'tamara'
-- SELECT prosrc ~ 'tamara' FROM pg_proc
--  WHERE proname IN ('assign_payment_receipt_no', 'grant_extra_usage_for_payment');  -- t, t
