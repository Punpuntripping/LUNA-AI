-- 246 — every monthly promo offer runs for 1 month instead of 2 (owner, 2026-12-13:
-- "from now on all the monthly offers is for 1 month instead of 2").
--
-- APPLIED to prod 2026-12-13 (data only, no deploy). Batches changed:
--   pro_t1_c       39.90  2 → 1   (profession offer, Pro tier 1)
--   pro_t2_a       59.90  2 → 1   (Pro tier 2)
--   pro_plus_t1_a  99.90  2 → 1   (Pro Plus)
--   max_t2_c      169.90  2 → 1   (Max)
-- Prices unchanged. Disabled batches untouched.
--
-- Existing seats keep their own promo_ends_at (claim time + 30 × months), and a
-- checkout quoted before the switch settles with the months stamped on its payment
-- (intro_offer_terms.offer_months) — promo-terms §2.2: changing a batch never changes
-- a held seat's price or months.
--
-- The web/app copy follows the quote's months (offer_months / months), so it switched
-- by itself; the one static line is promo-terms-ar.md §2.1 (updated with this file).
--
-- Verified at apply: 400 random users × 3 plans × as_new, promo_checkout_price before/after
-- in one transaction — same price + batch, months 2 → 1 only; promo_public_quote and
-- GET /payments/intro-offer + /payments/early-adopter = 1 month.
--
-- Rollback: UPDATE public.promo_batches SET months = 2, updated_at = now()
--            WHERE batch_id IN ('pro_t1_c','pro_t2_a','pro_plus_t1_a','max_t2_c');

BEGIN;

UPDATE public.promo_batches
   SET months = 1, updated_at = now()
 WHERE enabled AND months = 2;

DO $$
DECLARE n int;
BEGIN
    SELECT count(*) INTO n FROM public.promo_batches WHERE enabled AND months = 2;
    IF n <> 0 THEN RAISE EXCEPTION '246: still % enabled 2-month batches', n; END IF;
END $$;

COMMIT;
