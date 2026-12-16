-- ════════════════════════════════════════════════════════════════════════════
-- 252 — get_user_window_frees_at: when a spent rolling window is usable again
-- ════════════════════════════════════════════════════════════════════════════
--
-- THE BUG (owner report 2026-12-16): a blocked user saw "back in 29 minutes",
-- waited, and then saw "one day". The countdown for the two ROLLING point
-- windows (weekly, and the free plan's 30 days) was oldest-call + window
-- length. That is when the used figure first DROPS, not when it falls back
-- under the limit. A tiny oldest call ages out, the user is still over, and a
-- new and later time appears.
-- Measured over 30 days of unsent_messages:
--   * free 30-day blocks: 25 users were shown a time more than a day early,
--     the worst by ~25 days;
--   * paid weekly blocks: one subscriber was 5 h early.
-- Enforcement itself was always right: no block had used < limit.
-- The 5-hour session is a FIXED block that empties at anchor + 5 h, so its
-- countdown was already true. It is not touched here.
--
-- THE FIX: for each window, walk the calls the window's SUM counts, oldest
-- first. The window is usable again when, after a call ages out, what is
-- left is under the limit. frees_at = that call's created_at + window length.
-- shared/quota attaches it to the quota-state row only for a window that is
-- actually spent, and uses it in place of oldest + window. The gate's block,
-- the usage dialog, the deep-search gate, extra usage and the «تجدّد رصيدك»
-- job all read that row, so they all agree.
--
-- KEEP IN STEP WITH get_user_usage_windows (240 body): the call set here must
-- be EXACTLY the set its weekly / monthly SUMs count:
--   * no OCR rows (218);
--   * no calls of a message admitted on extra usage (240);
--   * nothing before usage_reset_at (137);
--   * weekly = last 7 days, monthly = the 30 days lc reads.
-- If that function's filter changes, change this one in the same migration.
--
-- Limits come in from the caller in USD (points / 100). They are the EFFECTIVE
-- limits get_user_quota_state already resolved (expiry fallback, overrides),
-- so the limit is defined in one place only. NULL limit = do not compute
-- (NULL out).
-- A window under its limit still gets a value (its oldest call + window). The
-- caller only asks about spent windows.
--
-- PURELY ADDITIVE: a new function. No existing function, view or grant
-- changes, so user_subscriptions_live is not touched. Apply BEFORE the backend
-- that calls it. If it is missing, the backend logs a warning and shows the
-- old countdown.
--
-- ACCESS: backend only (service role). EXECUTE revoked from PUBLIC, anon and
-- authenticated, the 093 stance for the usage RPCs (closes a cross-user
-- usage read through PostgREST).
-- Idempotent: CREATE OR REPLACE + REVOKE/GRANT are re-runnable.
-- ════════════════════════════════════════════════════════════════════════════

CREATE OR REPLACE FUNCTION public.get_user_window_frees_at(
    p_user_id            uuid,
    p_weekly_limit_usd   double precision,
    p_monthly_limit_usd  double precision
)
RETURNS TABLE(weekly_frees_at timestamptz, monthly_frees_at timestamptz)
LANGUAGE sql
STABLE
SET search_path TO 'public'
AS $function$
    WITH
    usage_reset AS (
        SELECT COALESCE(
                   (SELECT s.usage_reset_at
                      FROM public.user_subscriptions s
                     WHERE s.user_id = p_user_id),
                   '-infinity'::timestamptz) AS reset_at
    ),
    -- The calls the monthly SUM counts. The weekly SUM counts the subset of
    -- the last 7 days.
    counted AS (
        SELECT l.created_at, COALESCE(l.cost_usd, 0)::double precision AS cost
          FROM public.llm_calls l
          LEFT JOIN public.extra_usage_messages e ON e.message_id = l.message_id
         CROSS JOIN usage_reset ur
         WHERE l.user_id = p_user_id
           AND l.created_at >= now() - interval '30 days'
           AND l.subtype IS DISTINCT FROM 'ocr_extraction'           -- 218
           AND e.message_id IS NULL                                  -- 240
           AND l.created_at >= ur.reset_at                           -- 137
    ),
    -- left_after = what the window still holds once this call (and every
    -- older one) has aged out.
    wk AS (
        SELECT created_at,
               SUM(cost) OVER () - SUM(cost) OVER (ORDER BY created_at
                                                   ROWS UNBOUNDED PRECEDING) AS left_after
          FROM counted
         WHERE created_at >= now() - interval '7 days'
    ),
    mo AS (
        SELECT created_at,
               SUM(cost) OVER () - SUM(cost) OVER (ORDER BY created_at
                                                   ROWS UNBOUNDED PRECEDING) AS left_after
          FROM counted
    )
    SELECT
        CASE WHEN p_weekly_limit_usd IS NULL THEN NULL
             ELSE (SELECT min(created_at) FROM wk
                    WHERE left_after < p_weekly_limit_usd) + interval '7 days'
        END,
        CASE WHEN p_monthly_limit_usd IS NULL THEN NULL
             ELSE (SELECT min(created_at) FROM mo
                    WHERE left_after < p_monthly_limit_usd) + interval '30 days'
        END;
$function$;

REVOKE ALL ON FUNCTION public.get_user_window_frees_at(uuid, double precision, double precision)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.get_user_window_frees_at(uuid, double precision, double precision)
    TO service_role;

COMMENT ON FUNCTION public.get_user_window_frees_at(uuid, double precision, double precision) IS
  'When a spent rolling points window (weekly / 30-day) is back under its limit: '
  'the first counted call whose ageing-out leaves less than the limit, + window '
  'length (migration 252). Call set must match get_user_usage_windows. '
  'Backend only (service role).';
