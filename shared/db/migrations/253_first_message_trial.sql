-- =============================================================================
-- 253: automatic free trial at the first message, for every account
--      (owner 2026-12-16; replaces the unshipped app-only 239 of 2026-12-03)
-- =============================================================================
-- The app has no way to claim the free trial, so the trial is no longer
-- claimed: any account that may take it gets it the moment it sends a message,
-- on the web or in the app. No dialog, no button: message_service calls
-- claim_first_message_trial() before its quota gate.
--
-- Owner decisions 2026-12-16:
--   * Every account, any sign-in method, web or app.
--   * Same lengths as the web trial: legal / specialist / entrepreneur get
--     professions_plan_id (marketing_lawyer_7, 7 days), everyone else plan_id
--     (marketing_lawyer_3, 3 days) — free_trial_plan().
--   * Starts at the first message (not at signup).
--   * Every never-trialled free account qualifies, old ones too — exactly the
--     web trial's eligibility, free_trial_eligible().
--   * ONE trial only: the claim goes into free_trial_claims (UNIQUE user_id),
--     shared with the web limit-dialog trial.
--
-- The web campaign switch (free_trial_campaign.enabled) still governs both:
-- turning it off stops this too. auto_first_message is this path's own switch.
--
-- INERT until 253b flips free_trial_campaign.auto_first_message. Order:
--   apply 253 → deploy backend → apply 253b.
-- Off switch (instant): UPDATE public.free_trial_campaign SET auto_first_message = false WHERE id;
--   (the backend caches 'off' for 60 s, 'not_eligible' for 10 min)
-- Measure: SELECT * FROM public.free_trial_claims WHERE origin = 'first_message';

BEGIN;

SET LOCAL lock_timeout = '5s';

ALTER TABLE public.free_trial_campaign
    ADD COLUMN IF NOT EXISTS auto_first_message boolean NOT NULL DEFAULT false;

COMMENT ON COLUMN public.free_trial_campaign.auto_first_message IS
    'true = every eligible account gets the free trial automatically at its next message (253). Eligibility and length = free_trial_eligible / free_trial_plan, same as the web dialog.';

ALTER TABLE public.free_trial_claims
    ADD COLUMN IF NOT EXISTS origin text NOT NULL DEFAULT 'limit_dialog';

ALTER TABLE public.free_trial_claims
    DROP CONSTRAINT IF EXISTS free_trial_claims_origin_check;
ALTER TABLE public.free_trial_claims
    ADD CONSTRAINT free_trial_claims_origin_check
        CHECK (origin IN ('limit_dialog', 'first_message'));

COMMENT ON COLUMN public.free_trial_claims.origin IS
    'limit_dialog = claimed from the web «تجربة مجانية» offer (205); first_message = started automatically at a message (253).';

CREATE OR REPLACE FUNCTION public.claim_first_message_trial(p_user_id uuid)
RETURNS TABLE(trial_plan_id text, trial_name_ar text, trial_expires_at timestamptz,
              trial_days integer, action text)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
DECLARE
    v_plan text;
    v_exp  timestamptz;
BEGIN
    IF NOT COALESCE((SELECT c.auto_first_message FROM public.free_trial_campaign c WHERE c.id), false) THEN
        RETURN QUERY SELECT NULL::text, NULL::text, NULL::timestamptz, NULL::integer, 'off'::text;
        RETURN;
    END IF;

    -- Final answer first: the backend caches it and stops asking.
    IF EXISTS (SELECT 1 FROM public.free_trial_claims f WHERE f.user_id = p_user_id) THEN
        RETURN QUERY SELECT NULL::text, NULL::text, NULL::timestamptz, NULL::integer, 'claimed_before'::text;
        RETURN;
    END IF;

    -- Cheap read before the lock: paid accounts (most messages) answer here
    -- without taking a row lock on user_subscriptions.
    IF NOT public.free_trial_eligible(p_user_id) THEN
        RETURN QUERY SELECT NULL::text, NULL::text, NULL::timestamptz, NULL::integer, 'not_eligible'::text;
        RETURN;
    END IF;

    -- Serialises two sends racing on the same account, and a web-dialog claim
    -- (claim_free_trial takes the same lock).
    PERFORM 1
       FROM public.user_subscriptions s
      WHERE s.user_id = p_user_id
        FOR UPDATE;

    IF NOT FOUND OR NOT public.free_trial_eligible(p_user_id) THEN
        IF EXISTS (SELECT 1 FROM public.free_trial_claims f WHERE f.user_id = p_user_id) THEN
            RETURN QUERY SELECT NULL::text, NULL::text, NULL::timestamptz, NULL::integer, 'claimed_before'::text;
        ELSE
            RETURN QUERY SELECT NULL::text, NULL::text, NULL::timestamptz, NULL::integer, 'not_eligible'::text;
        END IF;
        RETURN;
    END IF;

    v_plan := public.free_trial_plan(p_user_id);

    UPDATE public.user_subscriptions s
       SET plan_id        = v_plan,
           source         = 'trial',
           started_at     = now(),
           usage_reset_at = now()
     WHERE s.user_id = p_user_id
    RETURNING s.expires_at INTO v_exp;

    INSERT INTO public.free_trial_claims (user_id, plan_id, expires_at, origin)
    VALUES (p_user_id, v_plan, v_exp, 'first_message');

    RETURN QUERY
        SELECT v_plan,
               p.name_ar,
               v_exp,
               p.duration_days,
               'claimed'::text
          FROM public.plans p
         WHERE p.plan_id = v_plan;
END;
$function$;

REVOKE ALL ON FUNCTION public.claim_first_message_trial(uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.claim_first_message_trial(uuid) TO service_role;

DO $selftest$
BEGIN
    IF (SELECT auto_first_message FROM public.free_trial_campaign WHERE id) IS DISTINCT FROM false THEN
        RAISE EXCEPTION '253: must land inert (auto_first_message = false)';
    END IF;
    IF EXISTS (SELECT 1 FROM public.free_trial_claims WHERE origin <> 'limit_dialog') THEN
        RAISE EXCEPTION '253: existing claims must all be limit_dialog';
    END IF;
    IF has_function_privilege('authenticated', 'public.claim_first_message_trial(uuid)', 'EXECUTE')
       OR has_function_privilege('anon', 'public.claim_first_message_trial(uuid)', 'EXECUTE') THEN
        RAISE EXCEPTION '253: claim_first_message_trial must be service_role only';
    END IF;
    IF (SELECT action FROM public.claim_first_message_trial(gen_random_uuid())) IS DISTINCT FROM 'off' THEN
        RAISE EXCEPTION '253: switched off, the claim must answer off';
    END IF;
    IF (SELECT p.duration_days FROM public.plans p JOIN public.free_trial_campaign c ON c.plan_id = p.plan_id WHERE c.id) IS DISTINCT FROM 3
       OR (SELECT p.duration_days FROM public.plans p JOIN public.free_trial_campaign c ON c.professions_plan_id = p.plan_id WHERE c.id) IS DISTINCT FROM 7 THEN
        RAISE EXCEPTION '253: campaign plans are not 3 / 7 days';
    END IF;
END
$selftest$;

COMMIT;
