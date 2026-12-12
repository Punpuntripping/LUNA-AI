-- Migration 245c: «عرض السنة الجديدة» — SEND (data; needs 245 + 245b).
--
-- 🚨 Run ONLY after the owner says "send" to the EXACT counts below
--    (bulk-publish rule). The counts are checked at run time: if the recount
--    differs from what was approved, NOTHING is sent — recount, re-ask, edit.
--
-- Plan: .claude/plans/new_year_offer.md §1 / §5 step 5. Owner 2026-12-12.
--
-- Who ("uses Rayhan now", D1): sent ≥1 message in a conversation, as of the
-- moment this runs. Frozen: people who start later never get it (not on 12-29
-- either). Which ONE plan each person is offered (D2/D3):
--   running max      → max       running pro_plus → pro_plus
--   everyone else (pro, basic, trial codes, free, lapsed, no row) → pro
-- Left out:
--   * a running plan billed by App Store / Google Play (checkout refuses them)
--   * a running yearly term (already yearly)
--   * the first-year offer for their plan already used (paid or refunded)
-- The preview accounts from 245b keep their rows (ON CONFLICT DO NOTHING).
--
-- Wave 1 is re-stamped published_at = now() so it sorts as today's message;
-- wave 2 stays at 2026-12-29 09:00 Riyadh and replaces it by itself.
--
-- Rollback (before anyone buys): DELETE FROM public.offer_campaign_recipients
--   WHERE campaign_id = 'new_year_2027' AND added_at >= '<run time>';
-- The messages vanish for anyone without a recipient row.

BEGIN;

DO $send$
DECLARE
    -- ── the counts the owner approved (edit before running) ───────────────
    -- = the WHOLE recipient list after the send, preview accounts included
    -- (12-12 recount: pro 820 incl. test@luna-legal.dev · pro_plus 1 ·
    --  max 6 customers + enterprise@ preview = 7).
    c_pro      CONSTANT int := 820;
    c_pro_plus CONSTANT int := 1;
    c_max      CONSTANT int := 7;
    -- ─────────────────────────────────────────────────────────────────────
    v_pro      int;
    v_pro_plus int;
    v_max      int;
    v_ends     timestamptz;
    v_n        int;
BEGIN
    SELECT ends_at INTO v_ends FROM public.offer_campaigns WHERE campaign_id = 'new_year_2027';
    IF v_ends IS NULL THEN RAISE EXCEPTION '245c: run 245b first (no campaign)'; END IF;
    IF now() >= v_ends THEN RAISE EXCEPTION '245c: the campaign has ended'; END IF;

    CREATE TEMP TABLE ny_send ON COMMIT DROP AS
    WITH base AS (
        SELECT u.user_id, s.plan_id, s.source, s.billing_term, s.expires_at,
               (s.plan_id IS NOT NULL AND (s.expires_at IS NULL OR s.expires_at > now())) AS running
          FROM public.users u
          LEFT JOIN public.user_subscriptions s ON s.user_id = u.user_id
         WHERE EXISTS (SELECT 1 FROM public.conversations c
                         JOIN public.messages m ON m.conversation_id = c.conversation_id
                        WHERE c.user_id = u.user_id AND m.role = 'user')
    ), assigned AS (
        SELECT b.*,
               CASE WHEN b.running AND b.plan_id = 'max'      THEN 'max'
                    WHEN b.running AND b.plan_id = 'pro_plus' THEN 'pro_plus'
                    ELSE 'pro' END AS offer_plan
          FROM base b
    )
    SELECT a.user_id, a.offer_plan
      FROM assigned a
     WHERE NOT (a.running AND a.expires_at IS NOT NULL
                AND a.source IN ('apple', 'google', 'test_store'))
       AND NOT (a.running AND a.billing_term = 'yearly')
       AND public.yearly_offer_available(a.user_id, a.offer_plan)
       AND NOT EXISTS (SELECT 1 FROM public.offer_campaign_recipients r
                        WHERE r.campaign_id = 'new_year_2027' AND r.user_id = a.user_id);

    -- The preview accounts are already recipients: counted with the new ones.
    SELECT count(*) FILTER (WHERE p = 'pro'),
           count(*) FILTER (WHERE p = 'pro_plus'),
           count(*) FILTER (WHERE p = 'max')
      INTO v_pro, v_pro_plus, v_max
      FROM (SELECT offer_plan AS p FROM ny_send
            UNION ALL
            SELECT plan_id FROM public.offer_campaign_recipients
             WHERE campaign_id = 'new_year_2027') x;

    IF (v_pro, v_pro_plus, v_max) IS DISTINCT FROM (c_pro, c_pro_plus, c_max) THEN
        RAISE EXCEPTION '245c: recount pro=% pro_plus=% max=% differs from the approved pro=% pro_plus=% max=% — nothing sent',
            v_pro, v_pro_plus, v_max, c_pro, c_pro_plus, c_max;
    END IF;

    INSERT INTO public.offer_campaign_recipients (campaign_id, user_id, plan_id)
    SELECT 'new_year_2027', user_id, offer_plan FROM ny_send
    ON CONFLICT (campaign_id, user_id) DO NOTHING;

    -- Wave 1 = the campaign's messages published before 12-29.
    UPDATE public.announcements
       SET published_at = now()
     WHERE offer_campaign_id = 'new_year_2027'
       AND published_at < '2026-12-29 00:00:00+03';
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF v_n <> 3 THEN RAISE EXCEPTION '245c: expected 3 wave-1 messages, found %', v_n; END IF;

    SELECT count(*) INTO v_n FROM public.offer_campaign_recipients WHERE campaign_id = 'new_year_2027';
    RAISE NOTICE '245c: sent — % recipients (pro %, pro_plus %, max %)', v_n, v_pro, v_pro_plus, v_max;
END
$send$;

COMMIT;

-- After: who bought
--   SELECT plan_id, count(*), sum(amount_sar) FROM public.payment_transactions
--    WHERE offer_campaign_id = 'new_year_2027' AND status = 'paid' GROUP BY 1;
