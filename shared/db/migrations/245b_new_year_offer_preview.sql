-- Migration 245b: «عرض السنة الجديدة» — PREVIEW (data; needs 245 applied).
--
-- Plan: .claude/plans/new_year_offer.md §5 step 4. Owner 2026-12-12.
--
-- Creates the campaign, its 3 prices and its 6 messages, with ONLY the preview
-- accounts below as recipients. Nobody else can see a message or get the price
-- (both are recipient-only, 245), so this is safe to run before the send.
--
--   campaign  new_year_2027 · slug new-year · ends 2027-01-06 00:00 Riyadh
--             (= the whole of 2027-01-05; users are never told the date)
--   prices    pro 690.90 · pro_plus 1,190.90 · max 1,690.90   (first year only)
--   wave 1    published now        — 3 messages, one per plan
--   wave 2    2026-12-29 09:00 Riyadh — the reminder; replaces wave 1 for each
--             person by itself (245: newest message of a campaign + plan wins)
--
-- Extra usage in the text = the weekly limit (244): 100 / 250 / 500.
-- Monthly equivalents: 690.90/12 = 57.58 · 1,190.90/12 = 99.24 · 1,690.90/12 = 140.91.
--
-- ⚠ A preview account whose running plan is billed by App Store / Google Play
--   sees the message, but /pay refuses it (store-managed) until that plan lapses.
--
-- Send to everyone = 245c (only after the owner says "send" to exact counts).
--
-- Rollback (removes prices, recipients, messages and their read receipts by
-- cascade; REFUSED once a payment names the campaign — end it instead):
--   DELETE FROM public.offer_campaigns WHERE campaign_id = 'new_year_2027';
-- End early (keeps the record):
--   UPDATE public.offer_campaigns SET ends_at = now() WHERE campaign_id = 'new_year_2027';

BEGIN;

-- ── campaign + prices ──────────────────────────────────────────────────────
INSERT INTO public.offer_campaigns (campaign_id, slug, title_ar, starts_at, ends_at)
VALUES ('new_year_2027', 'new-year', 'عرض السنة الجديدة', now(), '2027-01-06 00:00:00+03');

INSERT INTO public.offer_campaign_prices (campaign_id, plan_id, price_sar) VALUES
    ('new_year_2027', 'pro',      690.90),
    ('new_year_2027', 'pro_plus', 1190.90),
    ('new_year_2027', 'max',      1690.90);

-- ── preview recipients (edit this list; one plan per person) ───────────────
INSERT INTO public.offer_campaign_recipients (campaign_id, user_id, plan_id)
SELECT 'new_year_2027', u.user_id, v.plan_id
  FROM (VALUES
        ('enterprise@rayhanai.com', 'max'),
        ('test@luna-legal.dev',     'pro')
       ) AS v(email, plan_id)
  JOIN public.users u ON lower(u.email) = v.email;

-- ── messages: 3 plans × 2 waves ─────────────────────────────────────────────
-- The «المسار» layout (921ee20) + the price headline: line 1 is EXACTLY
-- `**<price>** ~~<list>~~`; the link-only line is the one tile; the last line
-- is the quiet note. link_label / link_url stay NULL (links live in the body).
WITH plan_text (plan_id, price_line, paragraph) AS (
    VALUES
    ('pro',
     '**690.90** ~~990.90~~',
     'اشترك في الباقة الاحترافية سنة كاملة، يعني أقل من 58 ريال في الشهر، ومعها 100 نقطة استخدام إضافي تشتغل تلقائياً إذا خلصت حدودك.'),
    ('pro_plus',
     '**1,190.90** ~~1,490.90~~',
     'اشترك في الباقة الاحترافية بلس سنة كاملة، يعني أقل من 100 ريال في الشهر، ومعها 250 نقطة استخدام إضافي تشتغل تلقائياً إذا خلصت حدودك.'),
    ('max',
     '**1,690.90** ~~1,990.90~~',
     'اشترك في الباقة القصوى سنة كاملة، يعني أقل من 141 ريال في الشهر، ومعها 500 نقطة استخدام إضافي تشتغل تلقائياً إذا خلصت حدودك.')
), wave (n, published_at, reminder) AS (
    VALUES
    (1, now(),                                      NULL),
    (2, '2026-12-29 09:00:00+03'::timestamptz,      'نذكّركم بـ«عرض السنة الجديدة»، وهو متاح لفترة محدودة.')
)
INSERT INTO public.announcements
       (title, body_md, audience, offer_campaign_id, offer_plan_id, published_at)
SELECT 'عرض السنة الجديدة — سنة كاملة من ريحان بسعر خاص',
       t.price_line || E'\n\n'
         || coalesce(w.reminder || E'\n\n', '')
         || t.paragraph || E'\n\n'
         || '[احصل على العرض](/pay/' || t.plan_id || '?term=yearly&offer=new-year)' || E'\n\n'
         || 'العرض لفترة محدودة وسعره للسنة الأولى.',
       'campaign', 'new_year_2027', t.plan_id, w.published_at
  FROM plan_text t CROSS JOIN wave w;

-- ── self-check ──────────────────────────────────────────────────────────────
DO $check$
DECLARE
    v_n      int;
    v_preview int;
    v_other  uuid;
    v_r      RECORD;
BEGIN
    SELECT count(*) INTO v_preview FROM public.offer_campaign_recipients
     WHERE campaign_id = 'new_year_2027';
    IF v_preview <> 2 THEN
        RAISE EXCEPTION '245b: expected 2 preview recipients, got % (an email not found?)', v_preview;
    END IF;

    SELECT count(*) INTO v_n FROM public.announcements WHERE offer_campaign_id = 'new_year_2027';
    IF v_n <> 6 THEN RAISE EXCEPTION '245b: expected 6 messages, got %', v_n; END IF;

    -- Each preview account: exactly ONE campaign message now (wave 1 of its plan),
    -- and the campaign price for its plan.
    FOR v_r IN SELECT user_id, plan_id FROM public.offer_campaign_recipients
                WHERE campaign_id = 'new_year_2027' LOOP
        SELECT count(*) INTO v_n
          FROM public.get_user_announcements(v_r.user_id) g
          JOIN public.announcements a ON a.announcement_id = g.announcement_id
         WHERE a.offer_campaign_id = 'new_year_2027';
        IF v_n <> 1 THEN
            RAISE EXCEPTION '245b: preview % should see 1 message, sees %', v_r.plan_id, v_n;
        END IF;
        IF (SELECT status FROM public.yearly_campaign_price(v_r.user_id, v_r.plan_id, 'new-year')) <> 'ok' THEN
            RAISE EXCEPTION '245b: preview % should be priced by the campaign', v_r.plan_id;
        END IF;
    END LOOP;

    -- Anyone else: no message, no price.
    SELECT u.user_id INTO v_other FROM public.users u
     WHERE NOT EXISTS (SELECT 1 FROM public.offer_campaign_recipients r
                        WHERE r.campaign_id = 'new_year_2027' AND r.user_id = u.user_id)
     ORDER BY u.created_at LIMIT 1;
    SELECT count(*) INTO v_n
      FROM public.get_user_announcements(v_other) g
      JOIN public.announcements a ON a.announcement_id = g.announcement_id
     WHERE a.offer_campaign_id = 'new_year_2027';
    IF v_n <> 0 THEN RAISE EXCEPTION '245b: a non-recipient sees the campaign'; END IF;
    IF (SELECT status FROM public.yearly_campaign_price(v_other, 'pro', 'new-year')) <> 'not_recipient' THEN
        RAISE EXCEPTION '245b: a non-recipient must not get the price';
    END IF;
END
$check$;

COMMIT;
