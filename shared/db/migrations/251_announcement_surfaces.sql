-- Migration 251: «رسائل ريحان» — where a message shows: the website, the apps, or both.
--
-- Owner request 2026-12-16 (store-app launch): a "download the app" message must
-- show on the website and NEVER inside the iPhone/Android apps.
--
--   announcements.surfaces  text[] NOT NULL DEFAULT '{web,app}'
--       a non-empty subset of {web, app}:
--         '{web,app}' = everywhere (the default — every existing row gets it, so
--                       nothing that is live today changes)
--         '{web}'     = website only        '{app}' = apps only
--
--   get_user_announcements_v2(p_user_id uuid, p_surface text)      NEW
--       What the backend calls from 251 on. = 245's get_user_announcements
--       + "p_surface is in a.surfaces". p_surface is 'web' or 'app'; anything
--       else (NULL included) matches nothing → no rows (fails closed). A
--       campaign message is replaced only by a newer one of its campaign + plan
--       that shows on the SAME surface.
--
--   get_user_announcements(p_user_id uuid)                           KEPT
--       Same signature and return type (the deployed backend calls it), plus
--       ONE predicate: only messages shown on EVERY surface ('{web,app}'). It
--       cannot tell the website from the app, so it must never return a message
--       that is not for both.
--
-- The caller's surface is decided by the backend, never by clients filtering:
-- a request with X-App-Platform ios|android (every app build sends it) is
-- 'app'; anything else (the website never sends it) is 'web'.
--
-- Deploy order — this migration first, the backend a few minutes later:
--   * old backend + 251 → still calls get_user_announcements(uuid). Narrowed,
--     it returns exactly what it returned before (every row today is
--     '{web,app}' — the self-check below proves it), and a '{web}' message can
--     never reach the app through it: not in the deploy gap, not after a
--     backend ROLLBACK to a pre-251 build.
--   * new backend before 251 → get_user_announcements_v2 does not exist
--     (PostgREST PGRST202); the backend falls back to get_user_announcements.
--     Before 251 no row can be web- or app-only (the column does not exist);
--     from 251 on that function returns '{web,app}' rows only. Safe either way.
--   → Publish a web-only message only once the new backend is live (until then
--     it shows nowhere — safe, but invisible on the website too).
--
-- Access: unchanged — announcements keeps RLS ON with no client policies; both
-- functions are EXECUTE-revoked from anon/authenticated (service_role only).
--
-- Rollback (in this order — LANGUAGE sql bodies are not dependency-tracked, so
-- dropping the column first would break get_user_announcements at call time):
--   1. the backend back on a pre-251 build (it calls get_user_announcements);
--   2. re-run 245 §4's get_user_announcements;
--   3. DROP FUNCTION public.get_user_announcements_v2(uuid, text);
--   4. ALTER TABLE public.announcements DROP COLUMN surfaces;  (drops its CHECK)
--
-- Idempotent.

BEGIN;

-- ALTER TABLE takes an ACCESS EXCLUSIVE lock on announcements until COMMIT.
-- Give up (nothing applied) rather than queue every live list request behind it.
SET LOCAL lock_timeout = '10s';

-- ════════════════════════════════════════════════════════════════════════════
-- 1. The column
-- ════════════════════════════════════════════════════════════════════════════
ALTER TABLE public.announcements
    ADD COLUMN IF NOT EXISTS surfaces text[] NOT NULL DEFAULT '{web,app}';

ALTER TABLE public.announcements DROP CONSTRAINT IF EXISTS announcements_surfaces_check;
ALTER TABLE public.announcements
    ADD CONSTRAINT announcements_surfaces_check CHECK (
        cardinality(surfaces) >= 1
        AND surfaces <@ ARRAY['web', 'app']::text[]
    );

COMMENT ON COLUMN public.announcements.surfaces IS
    '251: where the message shows — ''{web,app}'' (default), ''{web}'' website only, ''{app}'' apps only. '
    'App = a request with X-App-Platform ios|android; decided by the backend.';

-- What the live get_user_announcements returns right now, for the self-check in
-- §4 (it must return the same messages after §2 narrows it). Sample: the newest
-- sign-ups + the people who read messages most recently (paid, used_app and
-- campaign recipients among them).
CREATE TEMP TABLE _m251_users ON COMMIT DROP AS
SELECT user_id FROM (
    (SELECT user_id FROM public.users ORDER BY created_at DESC LIMIT 50)
    UNION
    (SELECT r.user_id FROM public.announcement_reads r
      GROUP BY r.user_id ORDER BY max(r.read_at) DESC LIMIT 100)
) s;

CREATE TEMP TABLE _m251_before ON COMMIT DROP AS
SELECT u.user_id, g.announcement_id
  FROM _m251_users u
 CROSS JOIN LATERAL public.get_user_announcements(u.user_id) g;

-- ════════════════════════════════════════════════════════════════════════════
-- 2. get_user_announcements(uuid) — the deployed backend's call, narrowed to
--    messages shown on EVERY surface. Body = live (245 §4) + ONE predicate.
-- ════════════════════════════════════════════════════════════════════════════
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
       AND a.surfaces @> ARRAY['web', 'app']::text[]   -- 251: every surface only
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
-- 3. get_user_announcements_v2(uuid, text) — the ONE definition of "what this
--    user may see on this surface" (189/237/245 + surfaces). Called by
--    backend/app/services/announcement_service.py for the list (bell count,
--    popup, /messages) and the mark-read visibility check.
-- ════════════════════════════════════════════════════════════════════════════
CREATE OR REPLACE FUNCTION public.get_user_announcements_v2(p_user_id uuid, p_surface text)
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
       AND p_surface = ANY (a.surfaces)               -- 251: NULL/unknown → no rows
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
                    AND p_surface = ANY (n.surfaces)  -- 251: replaced on the same surface only
                    AND n.published_at <= now()
                    AND n.published_at > a.published_at))
       )
     ORDER BY a.published_at DESC
     LIMIT 50;
$function$;

REVOKE EXECUTE ON FUNCTION public.get_user_announcements_v2(uuid, text) FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION public.get_user_announcements_v2(uuid, text) TO service_role;

-- ════════════════════════════════════════════════════════════════════════════
-- 4. Self-check — any failure aborts the whole migration (nothing applied)
-- ════════════════════════════════════════════════════════════════════════════
DO $check$
DECLARE
    v_u   uuid;
    v_web uuid;
    v_app uuid;
    v_n   int;
BEGIN
    -- 4a. The narrowed get_user_announcements returns exactly the messages it
    --     returned before 251 (the deployed backend sees no change).
    CREATE TEMP TABLE _m251_after ON COMMIT DROP AS
    SELECT u.user_id, g.announcement_id
      FROM _m251_users u
     CROSS JOIN LATERAL public.get_user_announcements(u.user_id) g;

    SELECT count(*) INTO v_n FROM (
        (SELECT user_id, announcement_id FROM _m251_before
         EXCEPT SELECT user_id, announcement_id FROM _m251_after)
        UNION ALL
        (SELECT user_id, announcement_id FROM _m251_after
         EXCEPT SELECT user_id, announcement_id FROM _m251_before)
    ) d;
    IF v_n <> 0 THEN
        RAISE EXCEPTION '251 self-check: get_user_announcements changed for % (user, message) pair(s)', v_n;
    END IF;

    -- 4b. v2 shows every one of those messages on BOTH surfaces.
    SELECT count(*) INTO v_n FROM (
        SELECT user_id, announcement_id FROM _m251_after
        EXCEPT
        SELECT u.user_id, g.announcement_id
          FROM _m251_users u
         CROSS JOIN (VALUES ('web'), ('app')) s(surface)
         CROSS JOIN LATERAL public.get_user_announcements_v2(u.user_id, s.surface) g
         GROUP BY u.user_id, g.announcement_id
        HAVING count(DISTINCT s.surface) = 2
    ) d;
    IF v_n <> 0 THEN
        RAISE EXCEPTION '251 self-check: v2 misses % everywhere-message(s) on web or app', v_n;
    END IF;

    -- 4c. A simulation on one real user, rolled back.
    SELECT user_id INTO v_u FROM public.users ORDER BY created_at LIMIT 1;
    IF v_u IS NULL THEN
        RAISE EXCEPTION '251 self-check: need a user';
    END IF;

    BEGIN
        INSERT INTO public.announcements (title, body_md, audience, surfaces, published_at)
        VALUES ('اختبار 251 ويب', 'اختبار', 'all', '{web}', now() - interval '1 minute')
        RETURNING announcement_id INTO v_web;
        INSERT INTO public.announcements (title, body_md, audience, surfaces, published_at)
        VALUES ('اختبار 251 تطبيق', 'اختبار', 'all', '{app}', now() - interval '1 minute')
        RETURNING announcement_id INTO v_app;

        SELECT count(*) INTO v_n FROM public.get_user_announcements_v2(v_u, 'web') g
         WHERE g.announcement_id = v_web;
        IF v_n <> 1 THEN RAISE EXCEPTION '251 self-check: web must see the web-only message'; END IF;
        SELECT count(*) INTO v_n FROM public.get_user_announcements_v2(v_u, 'web') g
         WHERE g.announcement_id = v_app;
        IF v_n <> 0 THEN RAISE EXCEPTION '251 self-check: web must not see the app-only message'; END IF;

        SELECT count(*) INTO v_n FROM public.get_user_announcements_v2(v_u, 'app') g
         WHERE g.announcement_id = v_web;
        IF v_n <> 0 THEN RAISE EXCEPTION '251 self-check: the app must not see the web-only message'; END IF;
        SELECT count(*) INTO v_n FROM public.get_user_announcements_v2(v_u, 'app') g
         WHERE g.announcement_id = v_app;
        IF v_n <> 1 THEN RAISE EXCEPTION '251 self-check: the app must see the app-only message'; END IF;

        SELECT count(*) INTO v_n FROM public.get_user_announcements(v_u) g
         WHERE g.announcement_id IN (v_web, v_app);
        IF v_n <> 0 THEN
            RAISE EXCEPTION '251 self-check: get_user_announcements must return everywhere-messages only';
        END IF;

        SELECT count(*) INTO v_n FROM public.get_user_announcements_v2(v_u, 'ios');
        IF v_n <> 0 THEN RAISE EXCEPTION '251 self-check: an unknown surface must see nothing'; END IF;
        SELECT count(*) INTO v_n FROM public.get_user_announcements_v2(v_u, NULL);
        IF v_n <> 0 THEN RAISE EXCEPTION '251 self-check: a NULL surface must see nothing'; END IF;

        BEGIN
            INSERT INTO public.announcements (title, body_md, audience, surfaces)
            VALUES ('اختبار 251', 'اختبار', 'all', '{}');
            RAISE EXCEPTION '251 self-check: an empty surfaces list was accepted';
        EXCEPTION WHEN check_violation THEN NULL;
        END;
        BEGIN
            INSERT INTO public.announcements (title, body_md, audience, surfaces)
            VALUES ('اختبار 251', 'اختبار', 'all', '{web,ios}');
            RAISE EXCEPTION '251 self-check: an unknown surface was accepted';
        EXCEPTION WHEN check_violation THEN NULL;
        END;

        RAISE EXCEPTION 'selftest_251_rollback';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM <> 'selftest_251_rollback' THEN
            RAISE;
        END IF;
    END;

    IF EXISTS (SELECT 1 FROM public.announcements WHERE title LIKE 'اختبار 251%') THEN
        RAISE EXCEPTION '251 self-check: the simulation was not rolled back';
    END IF;
END
$check$;

COMMIT;

-- Verification (after applying):
--   SELECT surfaces, count(*) FROM public.announcements GROUP BY 1;     -- {web,app} | all rows
--   SELECT pg_get_constraintdef(oid) FROM pg_constraint
--    WHERE conname = 'announcements_surfaces_check';
--   SELECT has_function_privilege('authenticated',
--          'public.get_user_announcements_v2(uuid, text)', 'EXECUTE');   -- f
--   SELECT has_function_privilege('authenticated',
--          'public.get_user_announcements(uuid)', 'EXECUTE');            -- f
