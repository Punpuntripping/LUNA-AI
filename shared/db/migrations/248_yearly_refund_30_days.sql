-- Migration 248: the yearly fee-deducted refund window is 30 days (was 7).
--
-- Owner 2026-12-13: every yearly payment that is NOT the first-year offer's
-- one full refund (list-price purchase, renewal, an offer after the full
-- refund is used) — card or Tamara — is refundable for 30 days from payment,
-- with the fee deducted. The first-year offer keeps its 100 %, no-fee, 30-day,
-- once-per-person refund (239 / 242).
--
-- The window itself is backend code (payment_service.YEARLY_REFUND_WINDOW);
-- the terms are frontend/content/legal/*. This migration only updates the copy
-- the in-app assistant reads (product_docs 'pricing', written by 239b).
-- DATA ONLY. Idempotent: a second run matches nothing.

BEGIN;

UPDATE product_docs
SET content_md = replace(
      content_md,
      'فيمكن استردادها خلال **7 أيام** من الدفع مع خصم رسوم الاسترداد.',
      'فيمكن استردادها خلال **30 يوماً** من الدفع مع خصم رسوم الاسترداد.'
    ),
    updated_at = now()
WHERE doc_key = 'pricing'
  AND content_md LIKE '%فيمكن استردادها خلال **7 أيام** من الدفع مع خصم رسوم الاسترداد.%';

COMMIT;

-- Verify:
--   SELECT count(*) FROM product_docs
--   WHERE doc_key = 'pricing' AND content_md LIKE '%استردادها خلال **30 يوماً**%';   -- 1
--   SELECT count(*) FROM product_docs
--   WHERE content_md LIKE '%استردادها خلال **7 أيام**%';                            -- 0
