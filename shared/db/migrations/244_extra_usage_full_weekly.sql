-- Migration 244: «الاستخدام الإضافي» = the plan's WEEKLY limit (was weekly ÷ 2).
--
-- Owner 2026-12-12 ("make the additional usage = the weekly usage, for all —
-- pro extra usage is 100"), for EVERY new yearly subscription, not only the
-- «عرض السنة الجديدة» purchases: pro 100, pro_plus 250, max 500.
--
-- Changes (nothing else in 240 moves):
--   * grant_extra_usage_for_payment — floor(points_weekly) instead of
--     floor(points_weekly / 2). Same top-up rule, same 365-day expiry, same
--     idempotence; renewals still grant nothing.
--   * product_docs.pricing — the sentence the agents quote (239b) now says the
--     weekly limit and 100 / 250 / 500.
--
-- No grant needs topping up: 0 yearly payments on 2026-12-12 (the one row in
-- extra_usage_grants is the voided pre-launch test grant).
--
-- Order: apply BEFORE the web deploy that shows 100 / 250 / 500 — a buyer
-- between the two then gets MORE than the page promised, never less.
--
-- Rollback: re-run 240's grant_extra_usage_for_payment, and the reverse
-- product_docs replace below.

BEGIN;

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

    -- Only a NEW yearly subscription paid on the web (owner: renewals grant
    -- nothing; yearly is web-only).
    IF v_pay.user_id IS NULL
       OR v_pay.status IS DISTINCT FROM 'paid'
       OR v_pay.billing_term IS DISTINCT FROM 'yearly'
       OR v_pay.initiated_by IS DISTINCT FROM 'user'
       OR v_pay.provider IS DISTINCT FROM 'moyasar' THEN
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

REVOKE ALL ON FUNCTION public.grant_extra_usage_for_payment(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.grant_extra_usage_for_payment(uuid) TO service_role;

UPDATE public.product_docs
   SET content_md = replace(
           content_md,
           E'يعادل نصف الحدّ الأسبوعي للباقة: 50 نقطة للاحترافية، و125 للاحترافية بلس، و250 للقصوى.',
           E'يعادل الحدّ الأسبوعي للباقة: 100 نقطة للاحترافية، و250 للاحترافية بلس، و500 للقصوى.'
       ),
       updated_at = now()
 WHERE doc_key = 'pricing'
   AND position(E'يعادل نصف الحدّ الأسبوعي للباقة' IN content_md) > 0;

DO $check$
DECLARE
    v_src text;
BEGIN
    SELECT pg_get_functiondef('public.grant_extra_usage_for_payment(uuid)'::regprocedure) INTO v_src;
    IF position('floor(p.points_weekly)' IN v_src) = 0 OR position('/ 2.0' IN v_src) > 0 THEN
        RAISE EXCEPTION '244: grant_extra_usage_for_payment still halves the weekly limit';
    END IF;
    IF (SELECT position(E'يعادل الحدّ الأسبوعي للباقة: 100 نقطة' IN content_md)
          FROM public.product_docs WHERE doc_key = 'pricing') = 0 THEN
        RAISE EXCEPTION '244: product_docs.pricing does not carry the new extra-usage sentence';
    END IF;
    IF (SELECT position(E'نصف الحدّ الأسبوعي' IN content_md)
          FROM public.product_docs WHERE doc_key = 'pricing') > 0 THEN
        RAISE EXCEPTION '244: product_docs.pricing still says half the weekly limit';
    END IF;
END
$check$;

COMMIT;

-- Rollback (product_docs half):
-- UPDATE public.product_docs SET content_md = replace(content_md,
--   E'يعادل الحدّ الأسبوعي للباقة: 100 نقطة للاحترافية، و250 للاحترافية بلس، و500 للقصوى.',
--   E'يعادل نصف الحدّ الأسبوعي للباقة: 50 نقطة للاحترافية، و125 للاحترافية بلس، و250 للقصوى.'),
--   updated_at = now() WHERE doc_key = 'pricing';
