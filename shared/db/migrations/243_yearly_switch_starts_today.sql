-- Migration 243: monthly → yearly starts the year TODAY, credited (owner 2026-12-09).
--
-- Owner: "we should collect the money from the day the user accept the offer,
-- for the upgrade or downgrade, the logic is we minus the days left (if max
-- subscribed with 160 and left 15 days then 1790.9-80)".
--
-- Before: a yearly purchase over a running monthly term of the SAME plan was
-- sold at the full yearly price and the year was STACKED after the month
-- (239: same plan running → expires_at + 365). After: the backend credits the
-- unused part of the month (upgrade_credit_sar > 0, cash basis) and this file
-- makes grant_plan start the year now() — exactly like a plan change already
-- does. A lower yearly plan (monthly max → yearly pro) needs nothing here: a
-- plan change already starts now() and is snapshotted for a refund; only the
-- backend's downgrade guard refused it.
--
-- THE SWITCH IS KEYED ON THE CREDIT, deliberately: a yearly payment over a
-- running monthly same-plan term starts the year now() ONLY when it carries
-- upgrade_credit_sar > 0. That one stamp is the invariant "the unused days
-- were paid back in the price" — so the year never both starts today without
-- a credit (the customer loses days) nor stacks with one (paid twice). It also
-- makes the deploy order safe: the pre-243 backend never credits a same-plan
-- purchase, so its rows still stack here; a credited row only comes from the
-- new backend. An uncredited one (a free trial / code term of the same plan
-- underneath) keeps stacking: the paid year starts after the free days.
--
-- Paid days beyond ONE plan period (a month bought twice) are not in the
-- credit (_upgrade_credit clamps to one period), so they are carried onto the
-- year instead of being lost.
--
-- stamp_payment_prior_snapshot: on that same switch it stamps the FULL prior
-- snapshot (prior_plan_id = the same plan, prior_expires_at, prior_billing_term)
-- so revoke_plan_grant's 'restored' branch (unchanged) puts the month back on a
-- refund. Its plan_id write is a no-op for the assignment trigger, which only
-- acts when plan_id CHANGES (read from prod 2026-12-09).
--
-- product_docs.pricing: the assistant's yearly paragraph gains the monthly →
-- yearly rule (no price, as that doc requires).
--
-- Order: apply 243 → deploy the backend (safe either way, see above).
-- Rollback: re-run sections 2 and 3 of 239_yearly_subscriptions.sql (the two
-- bodies this replaces; md5s in the guard) and the reverse product_docs replace.

BEGIN;

SET LOCAL lock_timeout = '5s';

-- ════════════════════════════════════════════════════════════════════════════
-- 0. Guards — the two rewritten bodies must still be 239's (md5 of prosrc read
--    from prod 2026-12-09), unless this file already ran (marker "(243)").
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
                ('public.grant_plan(uuid,text,text,uuid)',     '20222d1269b5fc22e436fcb19b56563d'),
                ('public.stamp_payment_prior_snapshot(uuid)',  '33a10633cd4b7848c4c69c242abe2b86')
               ) v(sig, old_md5)
    LOOP
        v_oid := to_regprocedure(r.sig);
        IF v_oid IS NULL THEN
            RAISE EXCEPTION '243: % is missing', r.sig;
        END IF;
        SELECT p.prosrc, p.proacl::text INTO v_src, v_acl FROM pg_proc p WHERE p.oid = v_oid;
        IF md5(v_src) IS DISTINCT FROM r.old_md5 AND position('(243)' IN v_src) = 0 THEN
            RAISE EXCEPTION '243: % changed in prod since this file was written (md5 % <> %). '
                            'Rebuild its new body from pg_get_functiondef before applying.',
                r.sig, md5(v_src), r.old_md5;
        END IF;
        IF v_acl IS DISTINCT FROM '{postgres=X/postgres,service_role=X/postgres}' THEN
            RAISE EXCEPTION '243: % has ACL %, expected {postgres=X/postgres,service_role=X/postgres}',
                r.sig, v_acl;
        END IF;
    END LOOP;

    -- revoke_plan_grant's 'restored' branch is what a refund of the switch
    -- relies on; it must still be 239's.
    IF position('(239)' IN (SELECT p.prosrc FROM pg_proc p
                             WHERE p.oid = to_regprocedure('public.revoke_plan_grant(uuid)'))) = 0 THEN
        RAISE EXCEPTION '243: revoke_plan_grant is not the 239 body';
    END IF;

    -- The assignment trigger must still only act on a plan_id CHANGE, or the
    -- same-plan restore would re-stamp expires_at (it is restated right after,
    -- but the contract is checked rather than assumed).
    IF position('IS DISTINCT FROM OLD.plan_id' IN (
           SELECT p.prosrc FROM pg_proc p
            WHERE p.oid = 'public.handle_subscription_assignment()'::regprocedure)) = 0 THEN
        RAISE EXCEPTION '243: handle_subscription_assignment no longer guards on a plan_id change';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'payment_transactions'
                      AND column_name = 'upgrade_credit_sar') THEN
        RAISE EXCEPTION '243: payment_transactions.upgrade_credit_sar is missing';
    END IF;
END
$guard$;

-- ════════════════════════════════════════════════════════════════════════════
-- 1. grant_plan — a credited month → year switch starts the year now()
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
-- (243) A CREDITED yearly payment (upgrade_credit_sar > 0) over a running
-- monthly term of the same plan is a switch, not a stack: the year starts
-- now(), and paid days beyond one plan period carry onto it. Uncredited, it
-- still stacks.
DECLARE
    v_dur      INTEGER;
    v_plandur  INTEGER;
    v_pay      RECORD;
    v_cur      RECORD;
    v_newexp   TIMESTAMPTZ;
    v_started  TIMESTAMPTZ := now();
    v_term     TEXT := 'standard';
    v_switch   BOOLEAN := false;
BEGIN
    SELECT duration_days INTO v_dur FROM public.plans p WHERE p.plan_id = p_plan_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'plan_unknown';
    END IF;
    v_plandur := v_dur;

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

    -- (243) nested, never one expression: v_pay is unassigned without a payment.
    IF p_payment_id IS NOT NULL AND v_term = 'yearly' THEN
        v_switch := COALESCE(
            COALESCE(v_pay.upgrade_credit_sar, 0) > 0
            AND v_cur.plan_id = p_plan_id
            AND v_cur.expires_at IS NOT NULL AND v_cur.expires_at > now()
            AND COALESCE(v_cur.billing_term, 'standard') <> 'yearly',
            false);
    END IF;

    IF v_dur IS NULL THEN
        v_newexp := NULL;
    ELSIF v_switch THEN
        -- (243) the year starts now; started_at stays now().
        v_newexp := now() + make_interval(days => v_dur)
                    + GREATEST(interval '0',
                               (v_cur.expires_at - now())
                               - make_interval(days => COALESCE(v_plandur, 0)));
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
-- 2. stamp_payment_prior_snapshot — the switch snapshots the month it replaces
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
-- (243) …except the CREDITED month → year switch, which grant_plan starts
-- now() instead of stacking: it is snapshotted in full (prior_plan_id = the
-- same plan), so a refund RESTORES the month instead of subtracting a year.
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

    IF v_cur.plan_id = v_pay.plan_id
       AND NOT (
           -- (243) the same condition grant_plan switches on
           COALESCE(v_pay.billing_term, 'standard') = 'yearly'
           AND COALESCE(v_pay.upgrade_credit_sar, 0) > 0
           AND v_cur.expires_at IS NOT NULL AND v_cur.expires_at > now()
           AND COALESCE(v_cur.billing_term, 'standard') <> 'yearly'
       ) THEN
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

REVOKE ALL ON FUNCTION public.grant_plan(uuid,text,text,uuid)        FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.stamp_payment_prior_snapshot(uuid)     FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.grant_plan(uuid,text,text,uuid)     TO service_role;
GRANT EXECUTE ON FUNCTION public.stamp_payment_prior_snapshot(uuid)  TO service_role;

-- ════════════════════════════════════════════════════════════════════════════
-- 3. The assistant's pricing doc — the monthly → yearly rule
-- ════════════════════════════════════════════════════════════════════════════
DO $doc$
BEGIN
    IF (SELECT position('الترقية من سنوي إلى سنوي أعلى فورية ويُحتسب ما تبقّى من قيمة الاشتراك الحالي. والتحويل إلى الشهري أو إلى باقة أقل يسري عند التجديد السنوي.' IN content_md) FROM public.product_docs WHERE doc_key = 'pricing') = 0
       AND (SELECT position('الانتقال من الاشتراك الشهري إلى الاشتراك السنوي فوري، في الباقة نفسها أو في باقة أعلى أو أقل: تبدأ السنة من يوم الدفع، ويُخصم من سعرها ما تبقّى من قيمة الاشتراك الشهري الحالي. الترقية من سنوي إلى سنوي أعلى فورية ويُحتسب ما تبقّى من قيمة الاشتراك الحالي. أما المشترك السنوي فتحويله إلى الشهري أو إلى باقة أقل يسري عند التجديد السنوي.' IN content_md) FROM public.product_docs WHERE doc_key = 'pricing') = 0 THEN
        RAISE EXCEPTION '243: the yearly upgrade sentence in product_docs.pricing was not found — merge by hand';
    END IF;
END
$doc$;

UPDATE public.product_docs
   SET content_md = replace(content_md, 'الترقية من سنوي إلى سنوي أعلى فورية ويُحتسب ما تبقّى من قيمة الاشتراك الحالي. والتحويل إلى الشهري أو إلى باقة أقل يسري عند التجديد السنوي.', 'الانتقال من الاشتراك الشهري إلى الاشتراك السنوي فوري، في الباقة نفسها أو في باقة أعلى أو أقل: تبدأ السنة من يوم الدفع، ويُخصم من سعرها ما تبقّى من قيمة الاشتراك الشهري الحالي. الترقية من سنوي إلى سنوي أعلى فورية ويُحتسب ما تبقّى من قيمة الاشتراك الحالي. أما المشترك السنوي فتحويله إلى الشهري أو إلى باقة أقل يسري عند التجديد السنوي.'),
       updated_at = now()
 WHERE doc_key = 'pricing'
   AND position('الترقية من سنوي إلى سنوي أعلى فورية ويُحتسب ما تبقّى من قيمة الاشتراك الحالي. والتحويل إلى الشهري أو إلى باقة أقل يسري عند التجديد السنوي.' IN content_md) > 0;

-- ════════════════════════════════════════════════════════════════════════════
-- 4. Checks
-- ════════════════════════════════════════════════════════════════════════════
DO $check$
BEGIN
    IF position('(243)' IN (SELECT p.prosrc FROM pg_proc p
                             WHERE p.oid = to_regprocedure('public.grant_plan(uuid,text,text,uuid)'))) = 0
       OR position('(243)' IN (SELECT p.prosrc FROM pg_proc p
                                WHERE p.oid = to_regprocedure('public.stamp_payment_prior_snapshot(uuid)'))) = 0 THEN
        RAISE EXCEPTION '243: a body was not replaced';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public'
           AND p.proname IN ('grant_plan', 'stamp_payment_prior_snapshot')
           AND p.proacl::text IS DISTINCT FROM '{postgres=X/postgres,service_role=X/postgres}'
    ) THEN
        RAISE EXCEPTION '243: a money RPC kept a client EXECUTE grant';
    END IF;
    IF (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public' AND p.proname IN ('grant_plan', 'stamp_payment_prior_snapshot')) <> 2 THEN
        RAISE EXCEPTION '243: an overloaded grant_plan / stamp_payment_prior_snapshot exists';
    END IF;
    IF (SELECT position('الانتقال من الاشتراك الشهري إلى الاشتراك السنوي فوري، في الباقة نفسها أو في باقة أعلى أو أقل: تبدأ السنة من يوم الدفع، ويُخصم من سعرها ما تبقّى من قيمة الاشتراك الشهري الحالي. الترقية من سنوي إلى سنوي أعلى فورية ويُحتسب ما تبقّى من قيمة الاشتراك الحالي. أما المشترك السنوي فتحويله إلى الشهري أو إلى باقة أقل يسري عند التجديد السنوي.' IN content_md) FROM public.product_docs WHERE doc_key = 'pricing') = 0 THEN
        RAISE EXCEPTION '243: product_docs.pricing does not carry the new rule';
    END IF;
    IF (SELECT content_md ~ '[0-9]+[.,][0-9]{2}' FROM public.product_docs WHERE doc_key = 'pricing') THEN
        RAISE EXCEPTION '243: product_docs.pricing now carries a price-like number';
    END IF;
END
$check$;

COMMIT;
