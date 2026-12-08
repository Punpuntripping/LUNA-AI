-- Migration 240: included extra usage («الاستخدام الإضافي») for yearly subscribers.
--
-- Plan: .claude/plans/yearly_and_extra_usage.md (owner decisions 2026-12-08).
-- Requires 239 (payment_transactions.billing_term).
--
-- Owner rules:
--   * only YEARLY subscribers get it; amount = plans.points_weekly / 2
--     (pro 50, pro_plus 125, max 250);
--   * granted with each NEW yearly subscription (initiated_by = 'user'; renewals
--     grant nothing, no refill); an upgrade tops the balance up to the new
--     plan's amount;
--   * every grant has its own expiry — 1 year = 365 days, the yearly term's own length
--     (interval '1 year' is 366 days across 29 Feb and would outlive the term);
--   * spent automatically once the 5-hour session or the weekly limit is used up.
--
-- Shape — a ledger, never a stored counter (the pre-079 drift lesson):
--   extra_usage_grants    credits, each with expires_at (later: paid packs = source 'purchase');
--   extra_usage_messages  the USER messages the gate admitted on extra usage; their
--                         llm_calls (llm_calls.message_id = the user message id) are the spend;
--   extra_usage_grant_balances / extra_usage_state  derive the balance at read time,
--                         spend allocated FIFO by expiry.
-- get_user_usage_windows drops tagged messages' calls from the session / weekly /
-- monthly sums, so extra spend never eats the regular windows.
--
-- Inert until the backend tags a message: with zero rows in extra_usage_messages
-- the replaced get_user_usage_windows returns exactly what it returned before
-- (self-checked below against every user with a call in the last 30 days).
--
-- Rollback: restore get_user_usage_windows from its pre-240 pg_get_functiondef
-- (md5 in the guard) FIRST, then DROP the four functions and the two tables.

BEGIN;

SET LOCAL lock_timeout = '5s';

-- ════════════════════════════════════════════════════════════════════════════
-- 0. Guards
-- ════════════════════════════════════════════════════════════════════════════
DO $guard$
DECLARE
    v_src TEXT;
    v_acl TEXT;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'payment_transactions'
                      AND column_name = 'billing_term') THEN
        RAISE EXCEPTION '240: apply 239 first (payment_transactions.billing_term missing)';
    END IF;

    SELECT p.prosrc, p.proacl::text INTO v_src, v_acl
      FROM pg_proc p WHERE p.oid = to_regprocedure('public.get_user_usage_windows(uuid)');
    IF v_src IS NULL THEN
        RAISE EXCEPTION '240: get_user_usage_windows(uuid) is missing';
    END IF;
    IF md5(v_src) IS DISTINCT FROM 'b4d94d613d3367543e3c3347d25b16d9'
       AND position('(240)' IN v_src) = 0 THEN
        RAISE EXCEPTION '240: get_user_usage_windows changed in prod since this file was written (md5 %). '
                        'Rebuild its new body from pg_get_functiondef before applying.', md5(v_src);
    END IF;
    IF v_acl IS DISTINCT FROM '{postgres=X/postgres,service_role=X/postgres}' THEN
        RAISE EXCEPTION '240: get_user_usage_windows has ACL %, expected service_role only', v_acl;
    END IF;
END
$guard$;

-- Baseline for the self-check: the CURRENT windows for every recently active user.
CREATE TEMP TABLE _240_before ON COMMIT DROP AS
SELECT u.user_id, w.*
  FROM (SELECT DISTINCT user_id FROM public.llm_calls
         WHERE created_at >= now() - interval '30 days' AND user_id IS NOT NULL) u
 CROSS JOIN LATERAL public.get_user_usage_windows(u.user_id) w;

-- ════════════════════════════════════════════════════════════════════════════
-- 1. Tables — service role only (RLS on, no client policy, client grants revoked)
-- ════════════════════════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS public.extra_usage_grants (
    grant_id    uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid        NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    points      numeric(10,2) NOT NULL CHECK (points > 0),
    source      text        NOT NULL CHECK (source IN ('yearly_subscription', 'manual', 'purchase')),
    plan_id     text,
    payment_id  uuid        REFERENCES public.payment_transactions(payment_id) ON DELETE SET NULL,
    granted_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    voided_at   timestamptz,
    void_reason text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT extra_usage_grants_expiry_check CHECK (expires_at > granted_at),
    CONSTRAINT extra_usage_grants_void_check   CHECK ((voided_at IS NULL) = (void_reason IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_extra_usage_grants_user_expiry
    ON public.extra_usage_grants (user_id, expires_at);
-- One grant per payment — makes grant_extra_usage_for_payment idempotent.
CREATE UNIQUE INDEX IF NOT EXISTS uniq_extra_usage_grants_payment
    ON public.extra_usage_grants (payment_id) WHERE payment_id IS NOT NULL;

COMMENT ON TABLE public.extra_usage_grants IS
    '240: extra-usage credits in points, each with its own expiry. Spend is derived (extra_usage_messages → llm_calls), never stored.';

CREATE TABLE IF NOT EXISTS public.extra_usage_messages (
    message_id uuid        PRIMARY KEY,
    user_id    uuid        NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    period     text        NOT NULL CHECK (period IN ('session', 'weekly')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_extra_usage_messages_user_created
    ON public.extra_usage_messages (user_id, created_at);

COMMENT ON TABLE public.extra_usage_messages IS
    '240: user messages the quota gate admitted on extra usage (period = the limit that was used up). '
    'Their llm_calls bill the extra balance and are excluded from the session/weekly windows.';

ALTER TABLE public.extra_usage_grants   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.extra_usage_messages ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.extra_usage_grants   FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.extra_usage_messages FROM PUBLIC, anon, authenticated;
GRANT ALL ON TABLE public.extra_usage_grants   TO service_role;
GRANT ALL ON TABLE public.extra_usage_messages TO service_role;

-- ════════════════════════════════════════════════════════════════════════════
-- 2. The balance — ONE allocation implementation
-- ════════════════════════════════════════════════════════════════════════════
-- Per grant (voided grants excluded entirely — a refunded grant's spend falls
-- onto the user's other grants): spend events are the tagged messages, in time
-- order, each worth Σ cost_usd × 100 of its non-OCR calls (OCR is billed in
-- pages, never points — same rule as the windows). Each event draws on grants
-- live at that instant (granted_at ≤ t < expires_at) that still have room,
-- earliest expiry first. Spend past every grant's room is absorbed.
CREATE OR REPLACE FUNCTION public.extra_usage_grant_balances(p_user_id uuid)
RETURNS TABLE(grant_id uuid, source text, plan_id text, payment_id uuid,
              points numeric, used numeric, remaining numeric,
              granted_at timestamptz, expires_at timestamptz)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
DECLARE
    g      public.extra_usage_grants[];
    used_a numeric[];
    n      integer;
    i      integer;
    e      RECORD;
    v_left numeric;
    v_take numeric;
    v_from timestamptz;
BEGIN
    SELECT array_agg(x ORDER BY x.expires_at, x.granted_at, x.grant_id)
      INTO g
      FROM public.extra_usage_grants x
     WHERE x.user_id = p_user_id
       AND x.voided_at IS NULL;

    n := COALESCE(array_length(g, 1), 0);
    IF n = 0 THEN
        RETURN;
    END IF;

    used_a := array_fill(0::numeric, ARRAY[n]);
    SELECT min(x.granted_at) INTO v_from
      FROM public.extra_usage_grants x
     WHERE x.user_id = p_user_id
       AND x.voided_at IS NULL;

    FOR e IN
        SELECT m.created_at AS ts,
               COALESCE(SUM(c.cost_usd), 0) * 100 AS pts
          FROM public.extra_usage_messages m
          LEFT JOIN public.llm_calls c
                 ON c.message_id = m.message_id
                AND c.subtype IS DISTINCT FROM 'ocr_extraction'
         WHERE m.user_id = p_user_id
           AND m.created_at >= v_from
         GROUP BY m.message_id, m.created_at
         ORDER BY m.created_at, m.message_id
    LOOP
        v_left := e.pts;
        FOR i IN 1..n LOOP
            EXIT WHEN v_left <= 0;
            IF (g[i]).granted_at <= e.ts AND e.ts < (g[i]).expires_at
               AND used_a[i] < (g[i]).points THEN
                v_take    := LEAST(v_left, (g[i]).points - used_a[i]);
                used_a[i] := used_a[i] + v_take;
                v_left    := v_left - v_take;
            END IF;
        END LOOP;
    END LOOP;

    FOR i IN 1..n LOOP
        grant_id   := (g[i]).grant_id;
        source     := (g[i]).source;
        plan_id    := (g[i]).plan_id;
        payment_id := (g[i]).payment_id;
        points     := (g[i]).points;
        used       := round(used_a[i], 2);
        remaining  := round(GREATEST((g[i]).points - used_a[i], 0), 2);
        granted_at := (g[i]).granted_at;
        expires_at := (g[i]).expires_at;
        RETURN NEXT;
    END LOOP;
END;
$function$;

-- What the gate and حدود الاستخدام read: totals over grants live NOW.
-- Always exactly one row (zeros + NULL expiry when there is nothing).
CREATE OR REPLACE FUNCTION public.extra_usage_state(p_user_id uuid)
RETURNS TABLE(granted_points numeric, remaining_points numeric, spent_points numeric,
              next_expires_at timestamptz, active_grants integer)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
    SELECT COALESCE(SUM(b.points), 0)::numeric,
           COALESCE(SUM(b.remaining), 0)::numeric,
           COALESCE(SUM(b.used), 0)::numeric,
           MIN(b.expires_at) FILTER (WHERE b.remaining > 0),
           COUNT(*)::integer
      FROM public.extra_usage_grant_balances(p_user_id) b
     WHERE b.granted_at <= now()
       AND b.expires_at > now();
$function$;

-- ════════════════════════════════════════════════════════════════════════════
-- 3. Grant / void — called by the backend at fulfilment / refund
-- ════════════════════════════════════════════════════════════════════════════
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

    -- weekly ÷ 2: pro 100 → 50, pro_plus 250 → 125, max 500 → 250.
    SELECT floor(p.points_weekly / 2.0) INTO v_amount
      FROM public.plans p WHERE p.plan_id = v_pay.plan_id;
    IF v_amount IS NULL OR v_amount <= 0 THEN
        RETURN 0;
    END IF;

    -- Top up to the plan's amount: what the user still holds from earlier
    -- yearly-subscription grants counts toward it (an upgrade Pro → Max with
    -- 30 left grants 220, so the balance reads 250).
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

CREATE OR REPLACE FUNCTION public.void_extra_usage_for_payment(p_payment_id uuid)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
-- A refunded payment takes its grant back. Idempotent; returns rows voided.
DECLARE
    v_n integer;
BEGIN
    UPDATE public.extra_usage_grants g
       SET voided_at = now(), void_reason = 'refund'
     WHERE g.payment_id = p_payment_id
       AND g.voided_at IS NULL;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    RETURN v_n;
END;
$function$;

-- ════════════════════════════════════════════════════════════════════════════
-- 4. get_user_usage_windows — extra-usage messages leave the points windows
-- ════════════════════════════════════════════════════════════════════════════
CREATE OR REPLACE FUNCTION public.get_user_usage_windows(p_user_id uuid)
RETURNS TABLE(session_cost double precision, weekly_cost double precision, ocr_pages bigint,
              session_oldest timestamp with time zone, weekly_oldest timestamp with time zone,
              ocr_oldest timestamp with time zone, monthly_cost double precision,
              monthly_oldest timestamp with time zone)
LANGUAGE sql
STABLE
AS $function$
    -- (240) Calls of a user message the gate admitted on extra usage
    -- (extra_usage_messages) are billed to the extra balance, so they leave the
    -- session / weekly / monthly POINT sums and the weekly / monthly oldest.
    -- The session ANCHOR still sees them (activity), and OCR pages are
    -- unaffected (pages are their own meter). No tagged message → identical
    -- to the 218 body.
    WITH RECURSIVE
    -- The reset floor, resolved once. Coalesced to -infinity so that "never
    -- reset" and "no subscription row at all" both mean "count everything".
    usage_reset AS (
        SELECT COALESCE(
                   (SELECT s.usage_reset_at
                      FROM public.user_subscriptions s
                     WHERE s.user_id = p_user_id),
                   '-infinity'::timestamptz) AS reset_at
    ),
    -- (240) one read of the user's 30 days, each call flagged.
    lc AS (
        SELECT l.created_at, l.cost_usd, l.subtype, l.pages_used,
               (e.message_id IS NOT NULL) AS on_extra
          FROM public.llm_calls l
          LEFT JOIN public.extra_usage_messages e ON e.message_id = l.message_id
         WHERE l.user_id = p_user_id
           AND l.created_at >= now() - interval '30 days'
    ),
    -- Anchor CTEs (083). UNFILTERED by usage_reset — filtering them would move
    -- the 5h block's start and hand the user a brand-new session.
    -- 218: `subtype` is carried ONLY so the session SUM can drop OCR rows; the
    -- anchor still sees every call (OCR is activity, just not points).
    calls AS (
        SELECT created_at, cost_usd, subtype, on_extra
        FROM lc
    ),
    flagged AS (
        SELECT created_at,
               created_at - lag(created_at) OVER (ORDER BY created_at) AS gap
        FROM calls
    ),
    burst_start AS (
        SELECT max(created_at) AS f
        FROM flagged
        WHERE gap IS NULL OR gap >= interval '5 hours'
    ),
    tiles AS (
        SELECT (SELECT f FROM burst_start) AS anchor
        WHERE (SELECT f FROM burst_start) IS NOT NULL
        UNION ALL
        SELECT (SELECT min(c.created_at) FROM calls c
                WHERE c.created_at >= t.anchor + interval '5 hours')
        FROM tiles t
        WHERE EXISTS (SELECT 1 FROM calls c
                      WHERE c.created_at >= t.anchor + interval '5 hours')
    ),
    sess AS (
        SELECT CASE WHEN a IS NOT NULL AND now() < a + interval '5 hours'
                    THEN a END AS anchor
        FROM (SELECT max(anchor) AS a FROM tiles) m
    )
    SELECT
        -- Session points: lower bound moves to the reset, UPPER bound stays
        -- anchor + 5h. Same window, same expiry, zero spend inside it.
        -- 218: OCR rows excluded — pages are their only charge.
        COALESCE((SELECT SUM(c.cost_usd)
                    FROM calls c, sess s, usage_reset u
                   WHERE s.anchor IS NOT NULL
                     AND c.subtype IS DISTINCT FROM 'ocr_extraction'
                     AND NOT c.on_extra                                       -- 240
                     AND c.created_at >= GREATEST(s.anchor, u.reset_at)
                     AND c.created_at <  s.anchor + interval '5 hours'), 0)::double precision,
        COALESCE(SUM(cost_usd) FILTER (
            WHERE subtype IS DISTINCT FROM 'ocr_extraction'                  -- 218
              AND NOT on_extra                                                -- 240
              AND created_at >= GREATEST(now() - interval '7 days', ur.reset_at)), 0)::double precision,
        -- OCR pages — FILTERED as of 137 (131 excluded these). A purchase buys
        -- back the page allowance; the 30-day roll-off stays for everyone who
        -- has not bought anything.
        COALESCE(SUM(pages_used) FILTER (
            WHERE created_at >= GREATEST(now() - interval '30 days', ur.reset_at)), 0)::bigint,
        -- The session ANCHOR, not an oldest call. Unfiltered on purpose.
        (SELECT anchor FROM sess),
        -- 218: matches the weekly SUM's filter (an OCR row frees no points
        -- when it rolls off, so it must not set the weekly countdown).
        MIN(created_at) FILTER (
            WHERE subtype IS DISTINCT FROM 'ocr_extraction'                  -- 218
              AND NOT on_extra                                                -- 240
              AND created_at >= GREATEST(now() - interval '7 days', ur.reset_at)),
        -- Matches the OCR sum's lower bound exactly (137): an unfiltered oldest
        -- beside a filtered sum is a lie with no visible symptom.
        MIN(created_at) FILTER (
            WHERE pages_used > 0
              AND created_at >= GREATEST(now() - interval '30 days', ur.reset_at)),
        COALESCE(SUM(cost_usd) FILTER (
            WHERE subtype IS DISTINCT FROM 'ocr_extraction'                  -- 218
              AND NOT on_extra                                                -- 240
              AND created_at >= ur.reset_at), 0)::double precision,
        MIN(created_at) FILTER (
            WHERE subtype IS DISTINCT FROM 'ocr_extraction'                  -- 218
              AND NOT on_extra                                                -- 240
              AND created_at >= ur.reset_at)
    FROM lc
    CROSS JOIN usage_reset ur;
$function$;

-- ════════════════════════════════════════════════════════════════════════════
-- 5. Privileges
-- ════════════════════════════════════════════════════════════════════════════
REVOKE ALL ON FUNCTION public.extra_usage_grant_balances(uuid)      FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.extra_usage_state(uuid)               FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.grant_extra_usage_for_payment(uuid)   FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.void_extra_usage_for_payment(uuid)    FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.get_user_usage_windows(uuid)          FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.extra_usage_grant_balances(uuid)    TO service_role;
GRANT EXECUTE ON FUNCTION public.extra_usage_state(uuid)             TO service_role;
GRANT EXECUTE ON FUNCTION public.grant_extra_usage_for_payment(uuid) TO service_role;
GRANT EXECUTE ON FUNCTION public.void_extra_usage_for_payment(uuid)  TO service_role;
GRANT EXECUTE ON FUNCTION public.get_user_usage_windows(uuid)        TO service_role;

-- ════════════════════════════════════════════════════════════════════════════
-- 6. Self-check — with no tagged message, every recent user's windows are
--    unchanged; privileges are service-role only.
-- ════════════════════════════════════════════════════════════════════════════
DO $check$
DECLARE
    v_n   integer;
    v_tot integer;
BEGIN
    SELECT count(*) INTO v_n FROM public.extra_usage_messages;
    IF v_n = 0 THEN
        SELECT count(*),
               count(*) FILTER (WHERE (b.session_cost, b.weekly_cost, b.ocr_pages,
                                       b.session_oldest, b.weekly_oldest, b.ocr_oldest,
                                       b.monthly_cost, b.monthly_oldest)
                                IS DISTINCT FROM
                                      (w.session_cost, w.weekly_cost, w.ocr_pages,
                                       w.session_oldest, w.weekly_oldest, w.ocr_oldest,
                                       w.monthly_cost, w.monthly_oldest))
          INTO v_tot, v_n
          FROM _240_before b
         CROSS JOIN LATERAL public.get_user_usage_windows(b.user_id) w;
        IF v_n <> 0 THEN
            RAISE EXCEPTION '240 self-check: % of % users'' windows changed with no tagged message', v_n, v_tot;
        END IF;
        RAISE NOTICE '240 self-check: windows identical for % recently active users', v_tot;
    ELSE
        RAISE NOTICE '240 self-check skipped: % tagged message(s) exist (re-run)', v_n;
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public'
           AND p.proname IN ('extra_usage_grant_balances','extra_usage_state',
                             'grant_extra_usage_for_payment','void_extra_usage_for_payment',
                             'get_user_usage_windows')
           AND p.proacl::text IS DISTINCT FROM '{postgres=X/postgres,service_role=X/postgres}'
    ) THEN
        RAISE EXCEPTION '240: an extra-usage RPC kept a client EXECUTE grant';
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.role_table_grants g
         WHERE g.table_schema = 'public'
           AND g.table_name IN ('extra_usage_grants', 'extra_usage_messages')
           AND g.grantee IN ('anon', 'authenticated')
    ) THEN
        RAISE EXCEPTION '240: a client role kept a grant on an extra-usage table';
    END IF;
END
$check$;

COMMIT;
