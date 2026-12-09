-- Migration 242: the yearly 30-day full refund is the FIRST-YEAR OFFER's alone.
--
-- Owner 2026-12-09: "the full month refund is on the offer only, otherwise it
-- will revert to a refund within the first week + the fees".
--   * a yearly purchase at the first-year OFFER price → 100 %, no fee, within
--     30 days (still once per person: yearly_full_refund_available, unchanged);
--   * every other yearly charge — a list-price purchase, a renewal, an offer
--     purchase after the person's one full refund is used → refundable for
--     7 days with the fee deducted (the backend's YEARLY_REFUND_WINDOW).
--
-- Only the stamp changes here: yearly_checkout_price answers 'full_30d' for an
-- offer sale only. The backend no longer stamps renewals 'full_30d' and never
-- treats a renewal as a full refund, whatever its stamp. No yearly payment
-- exists yet (0 rows with billing_term = 'yearly' on 2026-12-09), so nothing
-- needs re-stamping.
--
-- Rollback: re-run 239's yearly_checkout_price definition.

BEGIN;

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
        -- (242) the full refund is the first-year offer's alone
        CASE WHEN v_offer AND public.yearly_full_refund_available(p_user_id)
             THEN 'full_30d'::text ELSE NULL::text END;
END;
$function$;

REVOKE ALL ON FUNCTION public.yearly_checkout_price(uuid,text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.yearly_checkout_price(uuid,text) TO service_role;

COMMENT ON COLUMN public.payment_transactions.refund_policy IS
    '239/242: full_30d = a first-year OFFER purchase: 100% refundable, no fee, within 30 days of paid_at (once per person). NULL on a yearly row = 7 days, fee deducted; NULL on a standard row = the 24h rule.';

DO $check$
BEGIN
    IF position('v_offer AND public.yearly_full_refund_available' IN
                pg_get_functiondef('public.yearly_checkout_price(uuid,text)'::regprocedure)) = 0 THEN
        RAISE EXCEPTION '242: yearly_checkout_price was not replaced';
    END IF;
    IF has_function_privilege('anon', 'public.yearly_checkout_price(uuid,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.yearly_checkout_price(uuid,text)', 'EXECUTE') THEN
        RAISE EXCEPTION '242: yearly_checkout_price is executable by a client role';
    END IF;
END
$check$;

COMMIT;
