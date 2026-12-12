-- Migration 245: message-only yearly offer campaigns («عرض السنة الجديدة»).
--
-- Plan: .claude/plans/new_year_offer.md. Owner 2026-12-12:
--   * a lower first-year yearly price, reachable ONLY through a «رسائل ريحان»
--     message — /pricing, GET /payments/yearly and the plan picker never show it;
--   * each recipient is offered ONE plan (their plan's offer; free → pro);
--   * ends on a fixed date the user is never told;
--   * the message is sent again later (a newer message of the same campaign
--     replaces the older one for that person).
--
-- SCHEMA ONLY — inert until a campaign row exists (245b / 245c insert it).
--
--   offer_campaigns            one row per campaign (slug = the URL key ?offer=…)
--   offer_campaign_prices      its yearly first-year price per plan
--   offer_campaign_recipients  who may buy it, and which ONE plan (frozen at send)
--   payment_transactions.offer_campaign_id   the sale was priced by the campaign
--   yearly_campaign_price()    the ONE read checkout makes when ?offer= is present
--   announcements.offer_campaign_id / offer_plan_id + audience 'campaign'
--   get_user_announcements()   + the 'campaign' branch
--
-- A campaign sale IS the person's first-year offer (yearly_offer = true): it uses
-- the offer for that plan, carries the 30-day full refund while unused (242),
-- the extra usage (240/244), and renews at the yearly list price.
--
-- Access: every new table has RLS ON, NO client policies, and is revoked from
-- anon/authenticated (rule 6). Functions: service_role only.
--
-- Rollback: DROP the three tables (CASCADE drops the FK columns' constraints),
-- ALTER TABLE ... DROP COLUMN offer_campaign_id on payment_transactions and the
-- two announcements columns, re-run 237 (audience CHECK + get_user_announcements).

BEGIN;

-- ════════════════════════════════════════════════════════════════════════════
-- 1. Campaign tables
-- ════════════════════════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS public.offer_campaigns (
    campaign_id text PRIMARY KEY CHECK (campaign_id ~ '^[a-z0-9_]{1,40}$'),
    slug        text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9-]{1,32}$'),
    title_ar    text NOT NULL CHECK (length(btrim(title_ar)) BETWEEN 1 AND 60),
    starts_at   timestamptz NOT NULL,
    ends_at     timestamptz NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT offer_campaigns_window CHECK (ends_at > starts_at)
);
COMMENT ON TABLE public.offer_campaigns IS
    '245: a message-only yearly offer. ends_at is never shown to users («لفترة محدودة»).';

CREATE TABLE IF NOT EXISTS public.offer_campaign_prices (
    campaign_id text NOT NULL REFERENCES public.offer_campaigns(campaign_id) ON DELETE CASCADE,
    plan_id     text NOT NULL REFERENCES public.plans(plan_id),
    price_sar   numeric(10,2) NOT NULL CHECK (price_sar >= 1),
    PRIMARY KEY (campaign_id, plan_id)
);
COMMENT ON TABLE public.offer_campaign_prices IS
    '245: the campaign''s first-year YEARLY price per plan (before any month→year credit).';

CREATE TABLE IF NOT EXISTS public.offer_campaign_recipients (
    campaign_id text NOT NULL,
    user_id     uuid NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    plan_id     text NOT NULL,
    added_at    timestamptz NOT NULL DEFAULT now(),
    -- ONE plan per person per campaign.
    PRIMARY KEY (campaign_id, user_id),
    FOREIGN KEY (campaign_id, plan_id)
        REFERENCES public.offer_campaign_prices(campaign_id, plan_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS offer_campaign_recipients_user_idx
    ON public.offer_campaign_recipients (user_id);
COMMENT ON TABLE public.offer_campaign_recipients IS
    '245: who may buy the campaign price, and for which ONE plan. Frozen when the message is sent.';

ALTER TABLE public.offer_campaigns           ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.offer_campaign_prices     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.offer_campaign_recipients ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.offer_campaigns           FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.offer_campaign_prices     FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.offer_campaign_recipients FROM PUBLIC, anon, authenticated;
GRANT ALL ON TABLE public.offer_campaigns           TO service_role;
GRANT ALL ON TABLE public.offer_campaign_prices     TO service_role;
GRANT ALL ON TABLE public.offer_campaign_recipients TO service_role;

-- ════════════════════════════════════════════════════════════════════════════
-- 2. The sale row names its campaign
-- ════════════════════════════════════════════════════════════════════════════
ALTER TABLE public.payment_transactions
    ADD COLUMN IF NOT EXISTS offer_campaign_id text
        REFERENCES public.offer_campaigns(campaign_id);

ALTER TABLE public.payment_transactions
    DROP CONSTRAINT IF EXISTS payment_transactions_offer_campaign_check;
ALTER TABLE public.payment_transactions
    ADD CONSTRAINT payment_transactions_offer_campaign_check CHECK (
        offer_campaign_id IS NULL OR (billing_term = 'yearly' AND yearly_offer)
    );
CREATE INDEX IF NOT EXISTS payment_transactions_offer_campaign_idx
    ON public.payment_transactions (offer_campaign_id, user_id)
    WHERE offer_campaign_id IS NOT NULL;
COMMENT ON COLUMN public.payment_transactions.offer_campaign_id IS
    '245: priced by this offer campaign (a first-year offer sale: yearly_offer is true).';

-- ════════════════════════════════════════════════════════════════════════════
-- 3. The ONE price read for ?offer=<slug>
-- ════════════════════════════════════════════════════════════════════════════
-- Always ONE row. status:
--   ok            → price_sar = the campaign price, offer = true, refund_policy
--                   as 242 (full_30d while this person's full refund is unused)
--   not_found     → no campaign has this slug
--   not_on_sale   → the plan has no yearly price
--   not_started / ended → outside [starts_at, ends_at)
--   not_recipient → this user is not on the campaign's list
--   wrong_plan    → on the list, for another plan
--   used          → the first-year offer for this plan is already used (paid or
--                   refunded, 239's rule), or a campaign purchase exists
-- Anything but ok carries NULL prices: the caller prices the sale the ordinary
-- way (yearly_checkout_price) and tells the user why the offer did not apply.
CREATE OR REPLACE FUNCTION public.yearly_campaign_price(
    p_user_id uuid,
    p_plan_id text,
    p_slug    text
)
RETURNS TABLE(price_sar numeric, list_sar numeric, offer boolean, refund_policy text,
              campaign_id text, title_ar text, status text)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
DECLARE
    v_c       RECORD;
    v_list    numeric;
    v_price   numeric;
    v_r_plan  text;
BEGIN
    SELECT c.campaign_id, c.title_ar, c.starts_at, c.ends_at INTO v_c
      FROM public.offer_campaigns c
     WHERE c.slug = p_slug;
    IF NOT FOUND THEN
        RETURN QUERY SELECT NULL::numeric, NULL::numeric, false, NULL::text,
                            NULL::text, NULL::text, 'not_found'::text;
        RETURN;
    END IF;

    SELECT p.yearly_price_sar INTO v_list FROM public.plans p WHERE p.plan_id = p_plan_id;
    IF v_list IS NULL THEN
        RETURN QUERY SELECT NULL::numeric, NULL::numeric, false, NULL::text,
                            v_c.campaign_id, v_c.title_ar, 'not_on_sale'::text;
        RETURN;
    END IF;

    IF now() < v_c.starts_at OR now() >= v_c.ends_at THEN
        RETURN QUERY SELECT NULL::numeric, NULL::numeric, false, NULL::text,
                            v_c.campaign_id, v_c.title_ar,
                            (CASE WHEN now() < v_c.starts_at THEN 'not_started' ELSE 'ended' END)::text;
        RETURN;
    END IF;

    SELECT r.plan_id INTO v_r_plan
      FROM public.offer_campaign_recipients r
     WHERE r.campaign_id = v_c.campaign_id AND r.user_id = p_user_id;
    IF NOT FOUND THEN
        RETURN QUERY SELECT NULL::numeric, NULL::numeric, false, NULL::text,
                            v_c.campaign_id, v_c.title_ar, 'not_recipient'::text;
        RETURN;
    END IF;

    SELECT cp.price_sar INTO v_price
      FROM public.offer_campaign_prices cp
     WHERE cp.campaign_id = v_c.campaign_id AND cp.plan_id = p_plan_id;
    IF v_r_plan IS DISTINCT FROM p_plan_id OR v_price IS NULL THEN
        RETURN QUERY SELECT NULL::numeric, NULL::numeric, false, NULL::text,
                            v_c.campaign_id, v_c.title_ar, 'wrong_plan'::text;
        RETURN;
    END IF;

    IF NOT public.yearly_offer_available(p_user_id, p_plan_id)
       OR EXISTS (SELECT 1 FROM public.payment_transactions t
                   WHERE t.user_id = p_user_id
                     AND t.offer_campaign_id = v_c.campaign_id
                     AND t.status IN ('paid', 'refunded')) THEN
        RETURN QUERY SELECT NULL::numeric, NULL::numeric, false, NULL::text,
                            v_c.campaign_id, v_c.title_ar, 'used'::text;
        RETURN;
    END IF;

    RETURN QUERY SELECT
        round(LEAST(v_price, v_list), 2),
        round(v_list, 2),
        true,
        CASE WHEN public.yearly_full_refund_available(p_user_id)
             THEN 'full_30d'::text ELSE NULL::text END,
        v_c.campaign_id,
        v_c.title_ar,
        'ok'::text;
END;
$function$;

REVOKE ALL ON FUNCTION public.yearly_campaign_price(uuid,text,text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.yearly_campaign_price(uuid,text,text) TO service_role;

-- ════════════════════════════════════════════════════════════════════════════
-- 4. Campaign messages
-- ════════════════════════════════════════════════════════════════════════════
ALTER TABLE public.announcements
    ADD COLUMN IF NOT EXISTS offer_campaign_id text
        REFERENCES public.offer_campaigns(campaign_id) ON DELETE CASCADE,
    ADD COLUMN IF NOT EXISTS offer_plan_id text;

ALTER TABLE public.announcements DROP CONSTRAINT IF EXISTS announcements_audience_check;
ALTER TABLE public.announcements
    ADD CONSTRAINT announcements_audience_check
    CHECK (audience IN ('all', 'paid', 'used_app', 'campaign'));

ALTER TABLE public.announcements DROP CONSTRAINT IF EXISTS announcements_campaign_pair;
ALTER TABLE public.announcements
    ADD CONSTRAINT announcements_campaign_pair CHECK (
        (audience = 'campaign') = (offer_campaign_id IS NOT NULL AND offer_plan_id IS NOT NULL)
    );

COMMENT ON COLUMN public.announcements.offer_campaign_id IS
    '245: audience ''campaign'' — shown to this campaign''s recipients of offer_plan_id only.';

-- The ONE definition of "what this user may see" (189/237) + 'campaign':
-- a campaign message is listed only while ALL hold —
--   1. the user is a recipient of that campaign for the message's plan;
--   2. the campaign has not ended (it disappears at ends_at, read or not);
--   3. the user has not bought it (paid or refunded);
--   4. it is the NEWEST published message of that campaign + plan — the
--      reminder replaces the first message instead of popping up beside it.
CREATE OR REPLACE FUNCTION public.get_user_announcements(p_user_id uuid)
RETURNS TABLE(
    announcement_id uuid,
    title           text,
    body_md         text,
    link_label      text,
    link_url        text,
    published_at    timestamptz,
    is_read         boolean
)
LANGUAGE sql
STABLE
SET search_path TO 'public'
AS $function$
    WITH paid AS (
        SELECT EXISTS (
            SELECT 1
              FROM user_subscriptions s
              JOIN plans p ON p.plan_id = s.plan_id
             WHERE s.user_id = p_user_id
               AND p.price_sar IS NOT NULL
               AND (s.expires_at IS NULL OR s.expires_at > now())
        ) AS is_paid
    ),
    first_use AS (
        SELECT MIN(m.created_at) AS first_message_at
          FROM conversations c
          JOIN messages m ON m.conversation_id = c.conversation_id
         WHERE c.user_id = p_user_id
           AND m.role = 'user'
    )
    SELECT a.announcement_id, a.title, a.body_md, a.link_label, a.link_url,
           a.published_at, (r.user_id IS NOT NULL) AS is_read
      FROM announcements a
      CROSS JOIN paid
      CROSS JOIN first_use
      LEFT JOIN announcement_reads r
             ON r.announcement_id = a.announcement_id
            AND r.user_id = p_user_id
     WHERE a.published_at <= now()
       AND (
            a.audience = 'all'
         OR (a.audience = 'paid' AND paid.is_paid)
         OR (a.audience = 'used_app'
             AND first_use.first_message_at IS NOT NULL
             AND first_use.first_message_at < a.published_at)
         OR (a.audience = 'campaign'
             AND EXISTS (
                 SELECT 1
                   FROM offer_campaign_recipients cr
                   JOIN offer_campaigns oc ON oc.campaign_id = cr.campaign_id
                  WHERE cr.campaign_id = a.offer_campaign_id
                    AND cr.user_id = p_user_id
                    AND cr.plan_id = a.offer_plan_id
                    AND now() < oc.ends_at)
             AND NOT EXISTS (
                 SELECT 1 FROM payment_transactions t
                  WHERE t.user_id = p_user_id
                    AND t.offer_campaign_id = a.offer_campaign_id
                    AND t.status IN ('paid', 'refunded'))
             AND NOT EXISTS (
                 SELECT 1 FROM announcements n
                  WHERE n.audience = 'campaign'
                    AND n.offer_campaign_id = a.offer_campaign_id
                    AND n.offer_plan_id = a.offer_plan_id
                    AND n.published_at <= now()
                    AND n.published_at > a.published_at))
       )
     ORDER BY a.published_at DESC
     LIMIT 50;
$function$;

REVOKE EXECUTE ON FUNCTION public.get_user_announcements(uuid) FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION public.get_user_announcements(uuid) TO service_role;

-- ════════════════════════════════════════════════════════════════════════════
-- 5. Self-check — a simulation on two real users, rolled back
-- ════════════════════════════════════════════════════════════════════════════
DO $check$
DECLARE
    v_a  uuid;
    v_b  uuid;
    v_q  RECORD;
    v_w1 uuid;
    v_w2 uuid;
    v_n  int;
BEGIN
    -- Two users who have never paid a yearly offer for pro.
    SELECT u.user_id INTO v_a FROM public.users u
     WHERE public.yearly_offer_available(u.user_id, 'pro')
     ORDER BY u.created_at LIMIT 1;
    SELECT u.user_id INTO v_b FROM public.users u
     WHERE u.user_id <> v_a AND public.yearly_offer_available(u.user_id, 'pro')
     ORDER BY u.created_at LIMIT 1;
    IF v_a IS NULL OR v_b IS NULL THEN
        RAISE EXCEPTION '245 self-check: need two users';
    END IF;

    BEGIN
        INSERT INTO public.offer_campaigns (campaign_id, slug, title_ar, starts_at, ends_at)
        VALUES ('selftest_245', 'selftest-245', 'اختبار', now() - interval '1 hour', now() + interval '1 hour');
        INSERT INTO public.offer_campaign_prices VALUES ('selftest_245', 'pro', 10.00), ('selftest_245', 'max', 20.00);
        INSERT INTO public.offer_campaign_recipients (campaign_id, user_id, plan_id) VALUES ('selftest_245', v_a, 'pro');

        SELECT * INTO v_q FROM public.yearly_campaign_price(v_a, 'pro', 'selftest-245');
        IF v_q.status <> 'ok' OR v_q.price_sar <> 10.00 OR NOT v_q.offer
           OR v_q.campaign_id <> 'selftest_245' OR v_q.list_sar IS NULL THEN
            RAISE EXCEPTION '245 self-check: recipient/pro should be ok at 10.00, got %', row_to_json(v_q);
        END IF;
        SELECT * INTO v_q FROM public.yearly_campaign_price(v_a, 'max', 'selftest-245');
        IF v_q.status <> 'wrong_plan' OR v_q.price_sar IS NOT NULL THEN
            RAISE EXCEPTION '245 self-check: recipient/max should be wrong_plan, got %', row_to_json(v_q);
        END IF;
        SELECT * INTO v_q FROM public.yearly_campaign_price(v_b, 'pro', 'selftest-245');
        IF v_q.status <> 'not_recipient' THEN
            RAISE EXCEPTION '245 self-check: non-recipient should be not_recipient, got %', row_to_json(v_q);
        END IF;
        SELECT * INTO v_q FROM public.yearly_campaign_price(v_a, 'pro', 'no-such-slug');
        IF v_q.status <> 'not_found' THEN
            RAISE EXCEPTION '245 self-check: unknown slug should be not_found, got %', row_to_json(v_q);
        END IF;

        -- Messages: wave 1 (older) and wave 2 (newer) for pro, one for max.
        INSERT INTO public.announcements (title, body_md, audience, offer_campaign_id, offer_plan_id, published_at)
        VALUES ('اختبار 1', 'اختبار', 'campaign', 'selftest_245', 'pro', now() - interval '30 minutes')
        RETURNING announcement_id INTO v_w1;
        SELECT count(*) INTO v_n FROM public.get_user_announcements(v_a) g WHERE g.announcement_id = v_w1;
        IF v_n <> 1 THEN RAISE EXCEPTION '245 self-check: recipient should see wave 1'; END IF;
        SELECT count(*) INTO v_n FROM public.get_user_announcements(v_b) g WHERE g.announcement_id = v_w1;
        IF v_n <> 0 THEN RAISE EXCEPTION '245 self-check: non-recipient must not see wave 1'; END IF;

        INSERT INTO public.announcements (title, body_md, audience, offer_campaign_id, offer_plan_id, published_at)
        VALUES ('اختبار 2', 'اختبار', 'campaign', 'selftest_245', 'pro', now() - interval '10 minutes')
        RETURNING announcement_id INTO v_w2;
        SELECT count(*) INTO v_n FROM public.get_user_announcements(v_a) g WHERE g.announcement_id IN (v_w1, v_w2);
        IF v_n <> 1 OR NOT EXISTS (SELECT 1 FROM public.get_user_announcements(v_a) g WHERE g.announcement_id = v_w2) THEN
            RAISE EXCEPTION '245 self-check: wave 2 should replace wave 1';
        END IF;

        INSERT INTO public.announcements (title, body_md, audience, offer_campaign_id, offer_plan_id, published_at)
        VALUES ('اختبار max', 'اختبار', 'campaign', 'selftest_245', 'max', now() - interval '10 minutes');
        SELECT count(*) INTO v_n FROM public.get_user_announcements(v_a) g WHERE g.title = 'اختبار max';
        IF v_n <> 0 THEN RAISE EXCEPTION '245 self-check: a pro recipient must not see the max message'; END IF;

        -- After the end: no price, no message.
        UPDATE public.offer_campaigns SET starts_at = now() - interval '2 hours', ends_at = now() - interval '1 minute'
         WHERE campaign_id = 'selftest_245';
        SELECT * INTO v_q FROM public.yearly_campaign_price(v_a, 'pro', 'selftest-245');
        IF v_q.status <> 'ended' THEN
            RAISE EXCEPTION '245 self-check: should be ended, got %', row_to_json(v_q);
        END IF;
        SELECT count(*) INTO v_n FROM public.get_user_announcements(v_a) g WHERE g.announcement_id = v_w2;
        IF v_n <> 0 THEN RAISE EXCEPTION '245 self-check: messages must disappear after the end'; END IF;

        RAISE EXCEPTION 'selftest_245_rollback';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM <> 'selftest_245_rollback' THEN
            RAISE;
        END IF;
    END;

    IF EXISTS (SELECT 1 FROM public.offer_campaigns WHERE campaign_id = 'selftest_245') THEN
        RAISE EXCEPTION '245 self-check: the simulation was not rolled back';
    END IF;
END
$check$;

COMMIT;
