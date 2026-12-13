-- ════════════════════════════════════════════════════════════════════════════
-- 249 — quota_reset_notices: «تجدّد رصيدك» app push after a points block
-- ════════════════════════════════════════════════════════════════════════════
--
-- Owner request 2026-12-13: tell a user their usage has reset, so they know
-- they can use Rayhan again — the 5-hour session block, the weekly window and
-- the free plan's 30-day window — and only if they actually hit the limit
-- earlier. App push only (owner).
--
-- One row per user = their latest points block that has not been answered
-- yet. Written by message_service when a send is refused with
-- quota_exceeded (meter ord, reason limit); read by the 5-minute job in
-- backend/app/services/quota_reset_notice_service.py, which:
--   * pushes «تجدّد رصيدك» once get_user_quota_state shows points in every
--     window again, then stamps notified_at;
--   * moves next_check_at forward while the user is still out of points
--     (a rolling weekly window can still be spent after its oldest call ages);
--   * drops the row without a push if the user already came back and sent a
--     message, has no plan, or has no app install.
-- A later block upserts the row again (notified_at back to NULL).
--
-- PRIVACY: no content — user, period, times. The push itself is fixed text.
--
-- ACCESS: backend only (service role, bypasses RLS). RLS on with NO policies
-- and no client grants: no client ever reads or writes this table.
--
-- ACCOUNT DELETION: ON DELETE CASCADE from public.users.
-- Idempotent: re-runnable. Apply BEFORE deploying the backend that writes it
-- (a missing table only makes the best-effort write log a warning).
-- ════════════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS public.quota_reset_notices (
    user_id        uuid        PRIMARY KEY REFERENCES public.users(user_id) ON DELETE CASCADE,
    period         text        NOT NULL CHECK (period IN ('session', 'weekly', 'monthly')),
    blocked_at     timestamptz NOT NULL DEFAULT now(),
    next_check_at  timestamptz NOT NULL,
    notified_at    timestamptz,
    created_at     timestamptz NOT NULL DEFAULT now()
);

-- The job's scan: due rows not yet answered.
CREATE INDEX IF NOT EXISTS quota_reset_notices_due_idx
    ON public.quota_reset_notices (next_check_at)
    WHERE notified_at IS NULL;

ALTER TABLE public.quota_reset_notices ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.quota_reset_notices FROM anon, authenticated;

COMMENT ON TABLE public.quota_reset_notices IS
  'One row per user: latest points block awaiting the «تجدّد رصيدك» app push '
  '(migration 249). Backend-only (service role); RLS on, no policies, no client '
  'grants. Stores no content.';
