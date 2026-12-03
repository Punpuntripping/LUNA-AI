-- =============================================================================
-- 253b: turn on the automatic first-message free trial (owner 2026-12-16)
-- =============================================================================
-- Apply AFTER the backend that calls claim_first_message_trial() is live (253's
-- launch order). Before that nothing calls the function, so flipping early is
-- harmless but pointless.
--
-- Rollback (instant, no deploy; the backend caches 'off' for 60 s):
--   UPDATE public.free_trial_campaign SET auto_first_message = false, updated_at = now() WHERE id;

BEGIN;

SET LOCAL lock_timeout = '5s';

UPDATE public.free_trial_campaign
   SET auto_first_message = true,
       updated_at         = now()
 WHERE id;

DO $selftest$
BEGIN
    IF (SELECT auto_first_message FROM public.free_trial_campaign WHERE id) IS DISTINCT FROM true THEN
        RAISE EXCEPTION '253b: auto_first_message did not turn on';
    END IF;
    -- An unknown user: the switch is on, so the answer moves past 'off'.
    IF (SELECT action FROM public.claim_first_message_trial(gen_random_uuid())) IS DISTINCT FROM 'not_eligible' THEN
        RAISE EXCEPTION '253b: an unknown user must answer not_eligible';
    END IF;
END
$selftest$;

COMMIT;
