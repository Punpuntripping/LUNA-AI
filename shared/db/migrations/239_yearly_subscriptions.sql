-- Migration 239: yearly subscriptions for pro / pro_plus / max (web only).
--
-- Plan: .claude/plans/yearly_and_extra_usage.md (owner decisions 2026-12-08).
--
-- Yearly is NOT a new plan. A yearly subscriber keeps plan_id pro / pro_plus /
-- max, so every entitlement (quota, deep-search gate, paid features, parallel
-- caps, library, the app) is untouched, and get_user_quota_state keeps cutting
-- OCR / library allowance periods from plans.duration_days (30) — a yearly
-- subscriber's monthly allowances refresh every 30 days by construction.
-- What changes is the BILLING TERM:
--   * payment_transactions.billing_term = 'yearly' + term_days = 365 on the row
--     that pays for a year; grant_plan reads them from the payment;
--   * user_subscriptions.billing_term mirrors the running term;
--   * plans.yearly_price_sar / yearly_offer_price_sar price it.
--
-- DARK: this file leaves every yearly price NULL, so checkout refuses yearly
-- until the launch switch at the bottom (commented) is run. Applying 239 changes
-- behaviour for zero users: every existing row reads billing_term 'standard',
-- term_days NULL, and grant_plan / revoke_plan_grant / the prior snapshot answer
-- exactly as before for them (self-checked below).
--
-- Order: apply 239 → 240 → deploy the backend → launch switch → deploy the web.
-- The backend that reads these columns must NOT ship before 239 (it SELECTs and
-- writes billing_term / term_days / refund_policy).
--
-- Rollback (before any yearly row exists): restore the three function bodies
-- from their pre-239 pg_get_functiondef (md5s in the guard), DROP the three
-- yearly_* functions, DROP the added columns. After yearly rows exist, a
-- rollback is a data decision — look first.

BEGIN;

SET LOCAL lock_timeout = '5s';

-- ════════════════════════════════════════════════════════════════════════════
-- 0. Guards — the three rewritten bodies must still be the ones this file was
--    written against (md5 of prosrc, read from prod 2026-12-08), unless this
--    file already ran (marker "(239)" in the body).
-- ════════════════════════════════════════════════════════════════════════════
DO $guard$
DECLARE
    r     RECORD;
    v_oid OID;
    v_src TEXT;
    v_acl TEXT;
BEGIN
    FOR r IN
        SELECT *
          FROM (VALUES
                ('public.grant_plan(uuid,text,text,uuid)',             '4adcb3e2760116d9d24f8191c35a0fd8'),
                ('public.revoke_plan_grant(uuid)',                     '36e13e57b6fb39bc4ec2330f6fa7c2d3'),
                ('public.stamp_payment_prior_snapshot(uuid)',          '379ab9acd14469a3d3e3bf315279ee92')
               ) v(sig, old_md5)
    LOOP
        v_oid := to_regprocedure(r.sig);
        IF v_oid IS NULL THEN
            RAISE EXCEPTION '239: % is missing', r.sig;
        END IF;
        SELECT p.prosrc, p.proacl::text INTO v_src, v_acl FROM pg_proc p WHERE p.oid = v_oid;
        IF md5(v_src) IS DISTINCT FROM r.old_md5 AND position('(239)' IN v_src) = 0 THEN
            RAISE EXCEPTION '239: % changed in prod since this file was written (md5 % <> %). '
                            'Rebuild its new body from pg_get_functiondef before applying.',
                r.sig, md5(v_src), r.old_md5;
        END IF;
        IF v_acl IS DISTINCT FROM '{postgres=X/postgres,service_role=X/postgres}' THEN
            RAISE EXCEPTION '239: % has ACL %, expected {postgres=X/postgres,service_role=X/postgres}',
                r.sig, v_acl;
        END IF;
    END LOOP;

    -- The assignment trigger this file works around must still be the one
    -- that rewrites expires_at on a plan_id change (BEFORE UPDATE OF plan_id).
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger t
         WHERE t.tgrelid = 'public.user_subscriptions'::regclass
           AND NOT t.tgisinternal
           AND t.tgfoid = 'public.handle_subscription_assignment()'::regprocedure
    ) THEN
        RAISE EXCEPTION '239: handle_subscription_assignment trigger not found on user_subscriptions';
    END IF;
END
$guard$;

-- ════════════════════════════════════════════════════════════════════════════
-- 1. Columns
-- ════════════════════════════════════════════════════════════════════════════

-- plans — yearly prices. NULL yearly_price_sar = yearly not on sale.
ALTER TABLE public.plans
    ADD COLUMN IF NOT EXISTS yearly_price_sar       numeric(10,2),
    ADD COLUMN IF NOT EXISTS yearly_offer_price_sar numeric(10,2);

ALTER TABLE public.plans DROP CONSTRAINT IF EXISTS plans_yearly_price_check;
ALTER TABLE public.plans ADD CONSTRAINT plans_yearly_price_check CHECK (
    (yearly_price_sar IS NULL OR yearly_price_sar >= 0)
    AND (yearly_offer_price_sar IS NULL OR yearly_offer_price_sar >= 0)
    AND (yearly_offer_price_sar IS NULL
         OR (yearly_price_sar IS NOT NULL AND yearly_offer_price_sar <= yearly_price_sar))
);

COMMENT ON COLUMN public.plans.yearly_price_sar IS
    '239: yearly list price (renewals, and first purchases once the offer is used). NULL = yearly not on sale.';
COMMENT ON COLUMN public.plans.yearly_offer_price_sar IS
    '239: first-year offer price, once per person per plan (a refunded offer counts as used).';

-- payment_transactions — what term a payment bought.
ALTER TABLE public.payment_transactions
    ADD COLUMN IF NOT EXISTS billing_term       text    NOT NULL DEFAULT 'standard',
    ADD COLUMN IF NOT EXISTS term_days          integer,
    ADD COLUMN IF NOT EXISTS yearly_offer       boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS refund_policy      text,
    ADD COLUMN IF NOT EXISTS prior_billing_term text;

ALTER TABLE public.payment_transactions DROP CONSTRAINT IF EXISTS payment_transactions_billing_term_check;
ALTER TABLE public.payment_transactions ADD CONSTRAINT payment_transactions_billing_term_check CHECK (
    billing_term IN ('standard', 'yearly')
    AND (prior_billing_term IS NULL OR prior_billing_term IN ('standard', 'yearly'))
    AND (term_days IS NULL OR term_days > 0)
    AND (refund_policy IS NULL OR refund_policy = 'full_30d')
    AND (billing_term <> 'yearly' OR term_days IS NOT NULL)
    AND (NOT yearly_offer OR billing_term = 'yearly')
    AND (refund_policy IS NULL OR billing_term = 'yearly')
);

COMMENT ON COLUMN public.payment_transactions.billing_term IS
    '239: standard = the plan''s own duration_days; yearly = term_days (365).';
COMMENT ON COLUMN public.payment_transactions.term_days IS
    '239: days this payment buys; NULL = plans.duration_days. grant_plan / revoke_plan_grant read it.';
COMMENT ON COLUMN public.payment_transactions.yearly_offer IS
    '239: charged at plans.yearly_offer_price_sar (first year). Paid or refunded = the offer is used for that plan.';
COMMENT ON COLUMN public.payment_transactions.refund_policy IS
    '239: full_30d = 100% refundable, no fee, within 30 days of paid_at. Stamped at checkout / renewal; NULL = the standard 24h rule.';
COMMENT ON COLUMN public.payment_transactions.prior_billing_term IS
    '239: the subscription''s billing_term before this payment, for refund restore/subtract.';

-- user_subscriptions — the running term, and a scheduled term change.
ALTER TABLE public.user_subscriptions
    ADD COLUMN IF NOT EXISTS billing_term         text NOT NULL DEFAULT 'standard',
    ADD COLUMN IF NOT EXISTS renewal_billing_term text;

ALTER TABLE public.user_subscriptions DROP CONSTRAINT IF EXISTS user_subscriptions_billing_term_check;
ALTER TABLE public.user_subscriptions ADD CONSTRAINT user_subscriptions_billing_term_check CHECK (
    billing_term IN ('standard', 'yearly')
    AND (renewal_billing_term IS NULL OR renewal_billing_term IN ('standard', 'yearly'))
);

COMMENT ON COLUMN public.user_subscriptions.billing_term IS
    '239: the running term — standard (plan duration_days) or yearly. Written by grant_plan / revoke_plan_grant only.';
COMMENT ON COLUMN public.user_subscriptions.renewal_billing_term IS
    '239: a term change scheduled for the next renewal (with renewal_plan_id). NULL = renew on billing_term.';

-- ════════════════════════════════════════════════════════════════════════════
-- 2. grant_plan — the term comes from the payment
-- ════════════════════════════════════════════════════════════════════════════
CREATE OR REPLACE FUNCTION public.grant_plan(
    p_user_id    uuid,
    p_plan_id    text,
    p_source     text DEFAULT 'manual'::text,
    p_payment_id uuid DEFAULT NULL::uuid
)
RETURNS TABLE(plan_id text, name_ar text, expires_at timestamp with time zone)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
-- (239) A payment-backed grant buys COALESCE(payment.term_days,
-- plans.duration_days) days and sets the subscription's billing_term from the
-- payment. A grant with no payment keeps a running same-plan term's
-- billing_term (it stacks onto it) and is 'standard' otherwise.
DECLARE
    v_dur      INTEGER;
    v_pay      RECORD;
    v_cur      RECORD;
    v_newexp   TIMESTAMPTZ;
    v_started  TIMESTAMPTZ := now();
    v_term     TEXT := 'standard';
BEGIN
    SELECT duration_days INTO v_dur FROM public.plans p WHERE p.plan_id = p_plan_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'plan_unknown';
    END IF;

    IF p_payment_id IS NOT NULL THEN
        SELECT * INTO v_pay
          FROM public.payment_transactions t
         WHERE t.payment_id = p_payment_id
           FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'payment_not_found';
        END IF;
        IF v_pay.user_id <> p_user_id OR v_pay.plan_id <> p_plan_id THEN
            RAISE EXCEPTION 'payment_mismatch';
        END IF;
        IF v_pay.status <> 'paid' THEN
            RAISE EXCEPTION 'payment_not_paid';
        END IF;
        IF v_pay.fulfilled_at IS NOT NULL THEN
            RETURN QUERY
                SELECT s.plan_id,
                       (SELECT p.name_ar FROM public.plans p WHERE p.plan_id = s.plan_id),
                       s.expires_at
                  FROM public.user_subscriptions s
                 WHERE s.user_id = p_user_id;
            RETURN;
        END IF;

        -- (239) the term this payment bought
        v_term := COALESCE(v_pay.billing_term, 'standard');
        IF v_pay.term_days IS NOT NULL THEN
            v_dur := v_pay.term_days;
        END IF;
    END IF;

    SELECT s.plan_id, s.expires_at, s.started_at, s.billing_term INTO v_cur
      FROM public.user_subscriptions s
     WHERE s.user_id = p_user_id
       FOR UPDATE;

    -- (239) no payment + same plan still running → the grant stacks onto that
    -- term, so it keeps that term's billing_term.
    IF p_payment_id IS NULL
       AND v_cur.plan_id = p_plan_id
       AND v_cur.expires_at IS NOT NULL AND v_cur.expires_at > now() THEN
        v_term := COALESCE(v_cur.billing_term, 'standard');
    END IF;

    IF v_dur IS NULL THEN
        v_newexp := NULL;
    ELSIF v_cur.plan_id = p_plan_id
          AND v_cur.expires_at IS NOT NULL AND v_cur.expires_at > now() THEN
        v_newexp  := v_cur.expires_at + make_interval(days => v_dur);
        v_started := v_cur.started_at;
    ELSE
        v_newexp := now() + make_interval(days => v_dur);
    END IF;

    INSERT INTO public.user_subscriptions
        (user_id, plan_id, source, started_at, expires_at, redeemed_code)
    VALUES
        (p_user_id, p_plan_id, p_source, v_started, v_newexp, NULL)
    ON CONFLICT (user_id) DO UPDATE SET
        plan_id       = EXCLUDED.plan_id,
        source        = EXCLUDED.source,
        started_at    = EXCLUDED.started_at,
        expires_at    = EXCLUDED.expires_at,
        redeemed_code = CASE WHEN EXCLUDED.source = 'code'
                             THEN public.user_subscriptions.redeemed_code
                             ELSE NULL END,
        updated_at    = now();

    -- (239) handle_subscription_assignment (BEFORE UPDATE OF plan_id) rewrites
    -- expires_at to now() + plans.duration_days on every plan change, which
    -- would cut a yearly term to 30 days. Restate the term in a statement that
    -- does not touch plan_id. For a standard grant both values already match,
    -- so the WHERE makes this a no-op (zero rows) — pre-239 behaviour exactly.
    UPDATE public.user_subscriptions s
       SET expires_at   = v_newexp,
           billing_term = v_term,
           updated_at   = now()
     WHERE s.user_id = p_user_id
       AND (s.expires_at IS DISTINCT FROM v_newexp
            OR s.billing_term IS DISTINCT FROM v_term);

    IF p_payment_id IS NOT NULL THEN
        UPDATE public.payment_transactions t
           SET fulfilled_at = now(), updated_at = now()
         WHERE t.payment_id = p_payment_id;
    END IF;

    RETURN QUERY
        SELECT p_plan_id,
               (SELECT p.name_ar FROM public.plans p WHERE p.plan_id = p_plan_id),
               v_newexp;
END;
$function$;

-- ════════════════════════════════════════════════════════════════════════════
-- 3. stamp_payment_prior_snapshot — also the prior billing_term
-- ════════════════════════════════════════════════════════════════════════════
CREATE OR REPLACE FUNCTION public.stamp_payment_prior_snapshot(p_payment_id uuid)
RETURNS TABLE(prior_plan_id text, prior_expires_at timestamp with time zone)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
-- (239) Also stamps prior_billing_term. On a SAME-plan purchase (which
-- stacks, so no prior plan/expiry is snapshotted, exactly as before) it stamps
-- prior_billing_term alone: a month → year switch on the same plan must be able
-- to put billing_term back if the yearly payment is refunded.
DECLARE
    v_pay RECORD;
    v_cur RECORD;
BEGIN
    SELECT * INTO v_pay
      FROM public.payment_transactions t
     WHERE t.payment_id = p_payment_id
       FOR UPDATE;

    IF NOT FOUND THEN
        RAISE NOTICE 'stamp_payment_prior_snapshot: payment % not found', p_payment_id;
        RETURN QUERY SELECT NULL::text, NULL::timestamptz;
        RETURN;
    END IF;

    IF v_pay.fulfilled_at IS NOT NULL
       OR v_pay.prior_plan_id IS NOT NULL
       OR v_pay.prior_billing_term IS NOT NULL THEN
        RETURN QUERY SELECT v_pay.prior_plan_id, v_pay.prior_expires_at;
        RETURN;
    END IF;

    SELECT s.plan_id, s.expires_at, s.billing_term INTO v_cur
      FROM public.user_subscriptions s
     WHERE s.user_id = v_pay.user_id
       FOR UPDATE;

    IF NOT FOUND OR v_cur.plan_id IS NULL THEN
        RETURN QUERY SELECT NULL::text, NULL::timestamptz;
        RETURN;
    END IF;

    IF v_cur.plan_id = v_pay.plan_id THEN
        -- (239) same plan: no plan/expiry snapshot (pre-239), but keep the term.
        UPDATE public.payment_transactions t
           SET prior_billing_term = COALESCE(v_cur.billing_term, 'standard'),
               updated_at         = now()
         WHERE t.payment_id = p_payment_id
           AND t.fulfilled_at IS NULL;
        RETURN QUERY SELECT NULL::text, NULL::timestamptz;
        RETURN;
    END IF;

    UPDATE public.payment_transactions t
       SET prior_plan_id      = v_cur.plan_id,
           prior_expires_at   = v_cur.expires_at,
           prior_billing_term = COALESCE(v_cur.billing_term, 'standard'),
           updated_at         = now()
     WHERE t.payment_id = p_payment_id
       AND t.fulfilled_at IS NULL;

    RETURN QUERY SELECT v_cur.plan_id, v_cur.expires_at;
END;
$function$;

-- ════════════════════════════════════════════════════════════════════════════
-- 4. revoke_plan_grant — subtract the term the payment bought; restore the term
-- ════════════════════════════════════════════════════════════════════════════
CREATE OR REPLACE FUNCTION public.revoke_plan_grant(p_payment_id uuid)
RETURNS TABLE(plan_id text, name_ar text, expires_at timestamp with time zone, action text)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
-- (239) 'subtracted' takes back COALESCE(payment.term_days,
-- plans.duration_days) days (365 for a yearly payment, not 30) and puts the
-- prior billing_term back when one was stamped. 'restored' also restores the
-- prior billing_term. Both write in plan_id-free statements, so the assignment
-- trigger cannot re-stamp expires_at.
DECLARE
    v_pay    RECORD;
    v_sub    RECORD;
    v_hassub BOOLEAN;
    v_dur    INTEGER;
    v_newexp TIMESTAMPTZ;
    v_action TEXT;
BEGIN
    SELECT * INTO v_pay
      FROM public.payment_transactions t
     WHERE t.payment_id = p_payment_id
       FOR UPDATE;

    IF NOT FOUND THEN
        RAISE NOTICE 'revoke_plan_grant: payment % not found', p_payment_id;
        RETURN QUERY SELECT NULL::text, NULL::text, NULL::timestamptz,
                            'payment_not_found'::text;
        RETURN;
    END IF;

    IF v_pay.status <> 'refunded' THEN
        RAISE EXCEPTION 'payment_not_refunded';
    END IF;

    SELECT s.plan_id, s.expires_at, s.billing_term INTO v_sub
      FROM public.user_subscriptions s
     WHERE s.user_id = v_pay.user_id
       FOR UPDATE;
    v_hassub := FOUND;

    IF v_pay.revoked_at IS NOT NULL THEN
        v_action := 'already_revoked';
    ELSIF v_pay.fulfilled_at IS NULL THEN
        v_action := 'not_fulfilled';
    ELSIF NOT v_hassub OR v_sub.plan_id IS NULL THEN
        v_action := 'no_subscription';
    ELSIF v_sub.plan_id IS DISTINCT FROM v_pay.plan_id THEN
        v_action := 'plan_switched';
    ELSIF v_pay.prior_plan_id IS NOT NULL THEN
        UPDATE public.user_subscriptions s
           SET plan_id    = v_pay.prior_plan_id,
               updated_at = now()
         WHERE s.user_id = v_pay.user_id;

        UPDATE public.user_subscriptions s
           SET expires_at   = v_pay.prior_expires_at,
               billing_term = COALESCE(v_pay.prior_billing_term, 'standard'),
               updated_at   = now()
         WHERE s.user_id = v_pay.user_id;

        v_action := 'restored';
    ELSE
        SELECT p.duration_days INTO v_dur
          FROM public.plans p WHERE p.plan_id = v_pay.plan_id;
        v_dur := COALESCE(v_pay.term_days, v_dur);             -- (239)

        IF v_dur IS NULL OR v_sub.expires_at IS NULL THEN
            v_action := 'no_expiry';
        ELSE
            v_newexp := v_sub.expires_at - make_interval(days => v_dur);
            UPDATE public.user_subscriptions s
               SET expires_at   = v_newexp,
                   billing_term = COALESCE(v_pay.prior_billing_term, s.billing_term),
                   updated_at   = now()
             WHERE s.user_id = v_pay.user_id;
            v_action := 'subtracted';
        END IF;
    END IF;

    IF v_pay.revoked_at IS NULL THEN
        UPDATE public.payment_transactions t
           SET revoked_at = now(),
               updated_at = now()
         WHERE t.payment_id = p_payment_id;
    END IF;

    SELECT s.plan_id, s.expires_at INTO v_sub
      FROM public.user_subscriptions s
     WHERE s.user_id = v_pay.user_id;

    RETURN QUERY
        SELECT v_sub.plan_id,
               (SELECT p.name_ar FROM public.plans p WHERE p.plan_id = v_sub.plan_id),
               v_sub.expires_at,
               v_action;
END;
$function$;

-- ════════════════════════════════════════════════════════════════════════════
-- 5. Yearly pricing rules
-- ════════════════════════════════════════════════════════════════════════════

-- Offer = first year, once per person per plan. A paid OR refunded offer
-- payment uses it (owner 2026-12-08: a refunded offer counts as used).
CREATE OR REPLACE FUNCTION public.yearly_offer_available(p_user_id uuid, p_plan_id text)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
    SELECT EXISTS (
               SELECT 1 FROM public.plans p
                WHERE p.plan_id = p_plan_id
                  AND p.yearly_price_sar IS NOT NULL
                  AND p.yearly_offer_price_sar IS NOT NULL)
       AND NOT EXISTS (
               SELECT 1 FROM public.payment_transactions t
                WHERE t.user_id = p_user_id
                  AND t.plan_id = p_plan_id
                  AND t.yearly_offer
                  AND t.status IN ('paid', 'refunded'));
$function$;

-- The 30-day 100% refund on a NEW yearly purchase (initiated_by = 'user') is
-- once per person. Renewal charges are always full_30d and are not counted.
-- p_exclude_payment_id: the row being refunded right now.
CREATE OR REPLACE FUNCTION public.yearly_full_refund_available(
    p_user_id            uuid,
    p_exclude_payment_id uuid DEFAULT NULL
)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
    SELECT NOT EXISTS (
        SELECT 1 FROM public.payment_transactions t
         WHERE t.user_id = p_user_id
           AND t.refund_policy = 'full_30d'
           AND t.initiated_by = 'user'
           AND t.status = 'refunded'
           AND t.payment_id IS DISTINCT FROM p_exclude_payment_id);
$function$;

-- What a yearly checkout charges, before any upgrade credit. No row = yearly
-- is not on sale for that plan (yearly_price_sar NULL, or unknown plan).
CREATE OR REPLACE FUNCTION public.yearly_checkout_price(p_user_id uuid, p_plan_id text)
RETURNS TABLE(price_sar numeric, list_sar numeric, offer boolean, refund_policy text)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
DECLARE
    v_plan  RECORD;
    v_offer BOOLEAN;
BEGIN
    SELECT p.yearly_price_sar, p.yearly_offer_price_sar INTO v_plan
      FROM public.plans p
     WHERE p.plan_id = p_plan_id;

    IF NOT FOUND OR v_plan.yearly_price_sar IS NULL THEN
        RETURN;
    END IF;

    v_offer := v_plan.yearly_offer_price_sar IS NOT NULL
               AND public.yearly_offer_available(p_user_id, p_plan_id);

    RETURN QUERY SELECT
        round(CASE WHEN v_offer THEN v_plan.yearly_offer_price_sar
                   ELSE v_plan.yearly_price_sar END, 2),
        round(v_plan.yearly_price_sar, 2),
        v_offer,
        CASE WHEN public.yearly_full_refund_available(p_user_id)
             THEN 'full_30d'::text ELSE NULL::text END;
END;
$function$;

-- ════════════════════════════════════════════════════════════════════════════
-- 6. Privileges — service role only (the backend), like every money RPC.
--    Supabase's default privileges grant EXECUTE to anon/authenticated on new
--    functions, so the revokes are explicit.
-- ════════════════════════════════════════════════════════════════════════════
REVOKE ALL ON FUNCTION public.grant_plan(uuid,text,text,uuid)             FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.revoke_plan_grant(uuid)                     FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.stamp_payment_prior_snapshot(uuid)          FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.yearly_offer_available(uuid,text)           FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.yearly_full_refund_available(uuid,uuid)     FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.yearly_checkout_price(uuid,text)            FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.grant_plan(uuid,text,text,uuid)          TO service_role;
GRANT EXECUTE ON FUNCTION public.revoke_plan_grant(uuid)                  TO service_role;
GRANT EXECUTE ON FUNCTION public.stamp_payment_prior_snapshot(uuid)       TO service_role;
GRANT EXECUTE ON FUNCTION public.yearly_offer_available(uuid,text)        TO service_role;
GRANT EXECUTE ON FUNCTION public.yearly_full_refund_available(uuid,uuid)  TO service_role;
GRANT EXECUTE ON FUNCTION public.yearly_checkout_price(uuid,text)         TO service_role;

-- ════════════════════════════════════════════════════════════════════════════
-- 7. Static checks — dark state
-- ════════════════════════════════════════════════════════════════════════════
DO $check$
DECLARE
    v_n INTEGER;
BEGIN
    SELECT count(*) INTO v_n FROM public.plans WHERE yearly_price_sar IS NOT NULL;
    RAISE NOTICE '239: % plan(s) carry a yearly price (0 = dark; non-zero only on a re-run after the launch switch)', v_n;

    SELECT count(*) INTO v_n FROM public.payment_transactions
     WHERE billing_term <> 'standard' OR term_days IS NOT NULL OR yearly_offer OR refund_policy IS NOT NULL;
    RAISE NOTICE '239: % payment row(s) with a non-default term (expected 0 on first apply)', v_n;

    SELECT count(*) INTO v_n FROM public.user_subscriptions WHERE billing_term <> 'standard';
    RAISE NOTICE '239: % subscription(s) on a non-standard term (expected 0 on first apply)', v_n;

    FOR v_n IN
        SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public'
           AND p.proname IN ('grant_plan','revoke_plan_grant','stamp_payment_prior_snapshot',
                             'yearly_offer_available','yearly_full_refund_available','yearly_checkout_price')
         GROUP BY p.proname
    LOOP
        IF v_n <> 1 THEN
            RAISE EXCEPTION '239: an overloaded function exists (count %)', v_n;
        END IF;
    END LOOP;

    IF EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public'
           AND p.proname IN ('grant_plan','revoke_plan_grant','stamp_payment_prior_snapshot',
                             'yearly_offer_available','yearly_full_refund_available','yearly_checkout_price')
           AND p.proacl::text IS DISTINCT FROM '{postgres=X/postgres,service_role=X/postgres}'
    ) THEN
        RAISE EXCEPTION '239: a money RPC kept a client EXECUTE grant';
    END IF;
END
$check$;

COMMIT;

-- ════════════════════════════════════════════════════════════════════════════
-- LAUNCH SWITCH — run ONLY after the backend that understands billing_term is
-- live (owner prices 2026-12-08). Rollback = set both columns back to NULL.
-- ════════════════════════════════════════════════════════════════════════════
-- UPDATE public.plans SET yearly_price_sar =  990.90, yearly_offer_price_sar =  790.90 WHERE plan_id = 'pro';
-- UPDATE public.plans SET yearly_price_sar = 1490.90, yearly_offer_price_sar = 1290.90 WHERE plan_id = 'pro_plus';
-- UPDATE public.plans SET yearly_price_sar = 1990.90, yearly_offer_price_sar = 1790.90 WHERE plan_id = 'max';
