-- Migration 241: the Pro profession offer 19.90 → 39.90 for the first 2 months
-- (owner 2026-12-08: "move the 19.9 offer to 39.9 for 2 months, the same
-- categories"). Data only, no deploy: every screen reads the quote.
--
-- Same eligibility as before: the FIRST profession answer is legal /
-- specialist / entrepreneur (profession_only), once per person (promo_tier_used),
-- inside the intro window (intro_offer_campaign.ends_at), never while a Basic
-- term runs, never for a downgrade — all of that is promo_quote, untouched.
--
-- A new batch instead of editing pro_t1_a / pro_t1_b:
--   * the 20 live seats keep paying 19.90 either way (their price is frozen on
--     early_adopter_seats.price_sar), but a new batch keeps the history
--     readable — which seat sold at which price;
--   * a checkout quoted 19.90 before this runs still settles at 19.90
--     (claim_early_adopter_seat honours the stamped intro_offer_terms).
-- batch_order 3 (> 1): the free-trial rule (209: a trial claimer skips
-- batch_order 1) finds this batch too, so a trial claimer is quoted 39.90 × 2
-- like everyone else — the old 19.90 × 1 step for them is gone with the 19.90.
--
-- Rollback: UPDATE public.promo_batches SET enabled = (batch_id <> 'pro_t1_c')
--            WHERE batch_id IN ('pro_t1_a', 'pro_t1_b', 'pro_t1_c');

BEGIN;

INSERT INTO public.promo_batches
       (batch_id, plan_id, price_tier, batch_order, price_sar, months, seat_limit, profession_only, enabled)
VALUES ('pro_t1_c', 'pro', 1, 3, 39.90, 2, 500, true, true)
ON CONFLICT (batch_id) DO NOTHING;

UPDATE public.promo_batches
   SET enabled = false
 WHERE batch_id IN ('pro_t1_a', 'pro_t1_b')
   AND enabled;

DO $check$
DECLARE
    v_b public.promo_batches%ROWTYPE;
BEGIN
    SELECT * INTO v_b FROM public.promo_active_batch('pro', 1::smallint);
    IF NOT FOUND OR v_b.batch_id <> 'pro_t1_c' OR v_b.price_sar <> 39.90 OR v_b.months <> 2
       OR NOT v_b.profession_only THEN
        RAISE EXCEPTION '241: Pro tier 1 should now be pro_t1_c 39.90 × 2 (profession only), got %', v_b;
    END IF;
    IF EXISTS (SELECT 1 FROM public.promo_batches
                WHERE plan_id = 'pro' AND price_tier = 1 AND enabled AND price_sar < 39.90) THEN
        RAISE EXCEPTION '241: a Pro tier-1 batch under 39.90 is still on';
    END IF;
END
$check$;

COMMIT;
