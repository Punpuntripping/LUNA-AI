-- Migration 237: announcement audience 'used_app' — people who have used Rayhan.
--
-- Owner request 2026-11-28 (the «البحث الشامل» message): "shouldn't be for the new
-- user, add it for the user who have test it the app once at least".
--
-- 'used_app' = the user had sent at least one chat message BEFORE the
-- announcement's published_at. Frozen at publish time on purpose: someone who
-- signs up (or sends a first message) after the message went out never gets it.
-- Deleted conversations still count — the person did try the app.
--
-- Rewrites the CHECK on announcements.audience ('all' | 'paid' → + 'used_app')
-- and get_user_announcements() from 189 with ONE extra OR branch; 'all' and
-- 'paid' behave exactly as before. Clients never filter (the RPC is the rule).
--
-- Rollback: re-run 189's function body and CHECK (after moving any 'used_app'
-- row to 'all' or deleting it). Idempotent.

ALTER TABLE public.announcements
    DROP CONSTRAINT IF EXISTS announcements_audience_check;
ALTER TABLE public.announcements
    ADD CONSTRAINT announcements_audience_check
    CHECK (audience IN ('all', 'paid', 'used_app'));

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
       )
     ORDER BY a.published_at DESC
     LIMIT 50;
$function$;

REVOKE EXECUTE ON FUNCTION public.get_user_announcements(uuid) FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION public.get_user_announcements(uuid) TO service_role;

-- Self-checks (run after applying):
--   SELECT pg_get_constraintdef(oid) FROM pg_constraint
--    WHERE conname = 'announcements_audience_check';          -- includes 'used_app'
--   SELECT has_function_privilege('authenticated',
--          'public.get_user_announcements(uuid)', 'EXECUTE');  -- false
