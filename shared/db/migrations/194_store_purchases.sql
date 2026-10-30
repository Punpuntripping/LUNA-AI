-- ════════════════════════════════════════════════════════════════════════════
-- 194 — store purchases: Apple / Google / RevenueCat Test Store (mobile 4b)
-- ════════════════════════════════════════════════════════════════════════════
--
-- Spec: .claude/plans/mobile/08_phase4b_build_spec.md §1 (1.1–1.7) — THE
--       contract; 07_phase4_purchases.md §2–§3 (store catalog, backend B1–B7);
--       pricing_campaigns_v2.md §1–§2 (seats + batches, 192).
-- Depends on: 092 (payment_transactions, grant_plan), 079/091
--             (user_subscriptions + trg_user_subscriptions_assignment), 114
--             (trg_payment_receipt_no + assign_payment_receipt_no — REPLACED
--             here, A1), 120 (renewal_cancelled_at), 132
--             (renewal_failed_count, the initiated_by / period_start CHECKs,
--             uniq_payment_renewal_period — REBUILT here, A2), 138/183/192
--             (early_adopter_seats, claim_early_adopter_seat — REPLACED here
--             from 192 §6.7, A3), 192 (promo_batches,
--             payment_transactions.promo_batch_id, the V7 column grants).
--             ⚠ §0 refuses to run before 192, and refuses to replace a
--             function whose live body is not the one this file expects.
-- Idempotent: ADD COLUMN / CREATE TABLE / CREATE INDEX IF NOT EXISTS, named
--             constraints added only when absent, a seed that never re-inserts
--             a mapping it ever held, CREATE OR REPLACE on a NEW signature
--             guarded against overloads. Re-runnable, including after store
--             sales and batch rollovers.
-- Live state: the author's session had no Supabase MCP. The schema facts are
--             the main session's prod read of 2026-10-28 (latest applied =
--             193). §0 and §7 re-check every fact this file leans on, so drift
--             fails the run instead of being papered over.
--
-- ── WHY ─────────────────────────────────────────────────────────────────────
-- The app sells Pro / Max / Basic through Apple and Google via RevenueCat
-- (owner O1–O6, spec 08 §0). A store sale must land in the SAME ledger and the
-- SAME subscription row as a web sale — finance, the quota gate and the seat
-- batches all read those — but three things differ:
--   * the store, not Moyasar, took the money and owns the receipt, the refund
--     and the renewal (B4: Moyasar must never charge a store row);
--   * the store decides the term: expires_at is the STORE's expiry, never
--     now() + duration (grant_store_plan);
--   * a sale can be a sandbox / Test Store one (livemode = false) that must
--     never count as revenue or take a seat.
-- A discounted store sale must also find its seat batch. Store offers are
-- configured per batch and rolled over by hand (O4), so the mapping is DATA
-- with history (store_offer_batches), like the batches themselves (192).
--
-- ── SHIPS INERT ─────────────────────────────────────────────────────────────
-- Nothing writes a store row until the RevenueCat webhook (spec 08 §2.2) is
-- deployed AND configured; APP_IAP_ENABLED stays false. For today's paths:
--   * every Moyasar insert already satisfies both new CHECKs (provider
--     'moyasar', no store_transaction_id) and gets livemode = true;
--   * the new user_subscriptions columns are NULL on every row;
--   * grant_plan, the renewal engine's selection (source = 'payment') and
--     user_subscriptions_live are untouched;
--   * (A1) the receipt trigger still numbers every Moyasar row and every
--     provider-less row exactly as before; it only skips store providers, and
--     no store row exists yet;
--   * (A2) every live row is Moyasar, so the rebuilt renewal index holds
--     exactly the rows the old one held;
--   * (A3) every live payment is livemode = true (the default), so the claim
--     answers exactly as 192's;
--   * authenticated cannot read the new payment_transactions columns (192 V7:
--     column-level SELECT, deny-by-default for later columns). No client reads
--     them.
-- Applying this file therefore changes behaviour for ZERO users.
--
-- ── DEPLOY ORDER ────────────────────────────────────────────────────────────
-- 194 → backend (the "store" and "guards" agents select livemode / store_*
-- and call grant_store_plan; a missing column 42703s every query that names
-- it) → RevenueCat webhook → app. Spec 08 §8 step 3.
--
-- ── WHERE THIS FILE HAD TO INTERPRET THE CONTRACT ──────────────────────────
-- (I1) Seed idempotency (§1.3): a seed row is skipped when a LIVE row already
--      holds its (store, product_id, offer_kind, offer_ref) — whatever the
--      batch — OR the exact mapping ever existed, live or retired. "Skip only
--      if a live row exists" would RE-INSERT a promotional mapping retired by
--      a rollover (its key has no live row any more) on every re-run.
-- (I2) store_offer_batches: store / offer_kind are NOT NULL (a bare CHECK
--      lets NULL through), plus two guards. First, Apple sells intro +
--      promotional and Google developer_offer only (spec 07 §2.0–2.2). Second,
--      an intro's offer_ref is the literal 'intro'. With that, the per-product
--      intro index is implied by the per-offer one; both are created, as the
--      spec says. created_at added (valid_from can be back-dated, created_at
--      cannot).
-- (I3) payment_transactions_store_txn_check: provider ∈ {apple, google,
--      test_store} ⇔ store_transaction_id IS NOT NULL. A store row without the
--      key would fall outside the partial UNIQUE, so a re-delivered webhook
--      could insert it twice; a Moyasar row never has one. Spec §2.2 step 1
--      always sets it, so no planned write path changes.
-- (I4) grant_store_plan check order: source → plan → payment (FOR UPDATE) →
--      user / plan / provider = p_source (else payment_mismatch) → status →
--      already fulfilled (return the current row) → expiry. The expiry is
--      checked AFTER the idempotent return, so a retry carrying a now-stale
--      expiry still gets the no-op answer instead of a raise. p_payment_id
--      NULL → payment_not_found (a store grant is always payment-backed).
--      Mismatch uses IS DISTINCT FROM: grant_plan's `<>` lets a payment whose
--      user_id was SET NULL slip through. An infinite expiry is invalid too.
-- (I5) "Same plan + same store chain still running" = same plan_id AND same
--      source AND the payment's (non-NULL) store_original_transaction_id
--      equals the row's AND expires_at > now(). A Pro → Max upgrade on the
--      same Apple chain is a plan change → started_at = now().
-- (I6) The trigger trap (079 / 091 / 113): trg_user_subscriptions_assignment
--      re-stamps expires_at = now() + duration on any plan change, the upsert
--      included. The store's expiry is therefore written AGAIN, alone, after
--      the upsert.
-- (I7) renewal_failed_count := 0 in the upsert — 132's rule "reset on any new
--      paid grant". renewal_attempt_at (history) is left alone.
-- (I8) store_crossover_refunds: status DEFAULT 'pending', amount_sar
--      numeric(10,2) like the ledger.
-- (I9) No CHECK on store_period_type, nor on revenuecat_events.event_type /
--      store / environment / outcome. RevenueCat values are stored verbatim,
--      and a CHECK would turn a new upstream value into a 5xx retry loop.
-- (I10) Extra indexes: (provider, store_original_transaction_id) on the ledger
--      (refund / expiry lookups by chain), an index on every new FK, and the
--      two operator queues (unprocessed events, pending refunds).
-- (I11) The Google product ids are seeded exactly as §1.3 ('pro:monthly' =
--      RevenueCat's subscriptionId:basePlanId). The research report meant to
--      confirm the format (agents_reports/phase4_iap_research_2026-10-28.md)
--      was not in the repo when this file was written. If the format differs,
--      the fix is a rollover-style data change, not a schema change.
-- (I12) The behavioural self-test uses a FAKE account made through auth.users
--      (192's pattern), not an existing user: no real row is ever touched,
--      even inside the rolled-back block.
--
-- ── REVISION 2026-10-28 (backend audit) ────────────────────────────────────
-- (A1) Receipt numbers are Moyasar's only. assign_payment_receipt_no (114,
--      fired by trg_payment_receipt_no BEFORE UPDATE OF status) gains ONE
--      condition: COALESCE(NEW.provider, 'moyasar') = 'moyasar'. A store row
--      moved into 'paid' by an UPDATE can no longer take a number from the
--      series 117 keeps hole-free. This NARROWS the trigger, so 119's "widening
--      it means revisiting _expire_open_checkouts" note does not apply. §0
--      refuses unless the live body is 114's (or this file's, on a re-run).
-- (A2) The renewal double-charge guard is Moyasar's. uniq_payment_renewal_period
--      (132) is rebuilt with COALESCE(provider, 'moyasar') = 'moyasar' added to
--      its predicate. Store renewal rows (period_start = purchased_at) are
--      deduplicated by uniq_payment_store_txn instead. Built under a temp name,
--      old one dropped, new one renamed; skipped when the live predicate
--      already names provider. Every live row is Moyasar, so no uniqueness is
--      lost. The backend matches the index by NAME (23505), which is kept.
-- (A3) A second wall in claim_early_adopter_seat: no seat for a non-live
--      payment. The body is 192 §6.7 VERBATIM plus one change: t.livemode is
--      selected into v_pay, and right after idempotency key 1 a payment with
--      livemode false answers 'plan_not_eligible' (+ NOTICE). It comes after
--      key 1 so a seat that already exists is still reported, never hidden.
--      Same signature, RETURNS, SECURITY DEFINER, search_path and grants, so
--      192's single-overload guard stays green. §6b proves the live body was
--      192's before the replace; drift aborts the run.
-- Fix (coordinator): the §7.1 column alias `notnull` (reserved) → want_nn.
--
-- ── REVISION 2026-10-28 (security review M1) ───────────────────────────────
-- (A4) users.purchases_user_id uuid NOT NULL DEFAULT gen_random_uuid(), UNIQUE
--      (users_purchases_user_id_key). The RevenueCat app user id must be
--      OPAQUE: users.user_id also appears in email unsubscribe links, so
--      handing it to a third party links the two. Added nullable with the
--      default (a volatile default fills every existing row on the ADD — ~307
--      rows), NULLs backfilled (a no-op unless the column pre-existed), then SET
--      NOT NULL; the UNIQUE is added only when absent. New signups get one from
--      the default (handle_new_user names no columns for it).
--      Grants found and left untouched: public.users carries NO column-level
--      grants. authenticated keeps the TABLE-level SELECT that 166 kept, for
--      the 53 policies that sub-select users, and users_select_own (auth_id =
--      auth.uid()) scopes it to the caller's own row. A client can therefore
--      read its OWN purchases_user_id, which is the value /auth/me returns
--      anyway, and nobody else's. anon has no SELECT (166). The posture is
--      consistent, so no grant was added or revoked.
--
-- ── NOT DONE HERE, DELIBERATELY ────────────────────────────────────────────
--   * grant_plan is untouched (113's rule: never blind-replace the money
--     path). Store Basic keeps calling it (spec §1.6), and it neither sets nor
--     clears user_subscriptions.store_product_id / store_original_transaction_id.
--     After a web, code or store-Basic grant those can therefore name an OLD
--     chain: store-event handlers must match source AND plan_id AND chain.
--   * No source CHECK on user_subscriptions (spec §1.2).
--   * No retention job for revenuecat_events (ids only, no body).
--
-- ── LOCKS ───────────────────────────────────────────────────────────────────
-- ALTER TABLE takes ACCESS EXCLUSIVE on payment_transactions AND
-- user_subscriptions (every quota read waits) until COMMIT, self-tests
-- included — well under a second. Every ADD COLUMN is metadata-only (NULL, or
-- a constant default). The new unique index and the rebuilt renewal index
-- (A2) each scan a ledger of ~100 rows, under the lock already held.
-- (A4) is the one REWRITE: ADD COLUMN with a volatile default rewrites
-- public.users (~307 rows) under ACCESS EXCLUSIVE, so every request that
-- resolves its user, and every RLS policy that sub-selects users, waits for
-- COMMIT. That is milliseconds at this size, but apply in a quiet minute.
-- lock_timeout fails fast instead of queueing every request behind this
-- transaction. The behavioural self-test inserts a fake auth.users row: run as
-- postgres (SQL editor / the pooler URL), like 192.
--
-- ⚠ RECEIPT SEQUENCE: no self-test moves a Moyasar row into 'paid' — that
-- would draw a real receipt number (nextval is not transactional) and the
-- series must stay gap-free (117). [K] checks only the store half; the
-- Moyasar half is proven statically (§7: the new body is 114's plus one AND).

BEGIN;

SET LOCAL lock_timeout = '5s';

-- ── 0. 192 must be live; every column grant_store_plan writes must exist;
--       the two functions this file REPLACES are snapshotted (A1, A3) ───────
DO $$
DECLARE
    v_n   INTEGER;
    v_row RECORD;
BEGIN
    -- (A1) the receipt trigger is still 114's: the function exists and the
    -- trigger calls it. Its body is snapshotted (whitespace-normalised md5) and
    -- judged right after the replace in §1b — 113's rule: never blind-replace
    -- a money path.
    IF to_regprocedure('public.assign_payment_receipt_no()') IS NULL
       OR NOT EXISTS (SELECT 1 FROM pg_trigger tg
                       WHERE tg.tgrelid = 'public.payment_transactions'::regclass
                         AND tg.tgname = 'trg_payment_receipt_no'
                         AND NOT tg.tgisinternal
                         AND tg.tgfoid = to_regprocedure('public.assign_payment_receipt_no()')::oid) THEN
        RAISE EXCEPTION
            '194: trg_payment_receipt_no / assign_payment_receipt_no() are not as 114 left them — '
            'read them live before applying. Nothing changed.';
    END IF;
    PERFORM set_config('m194.receipt_src_md5',
        (SELECT md5(btrim(regexp_replace(p.prosrc, '\s+', ' ', 'g')))
           FROM pg_proc p
          WHERE p.oid = to_regprocedure('public.assign_payment_receipt_no()')),
        true);

    -- (A3) claim_early_adopter_seat: exactly one overload with 192's signature
    -- (a CREATE OR REPLACE on another signature would add a second overload —
    -- PGRST203, and 192's guard goes red). Body snapshotted, judged in §6b.
    SELECT count(*) INTO v_n
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND p.proname = 'claim_early_adopter_seat';
    IF v_n <> 1 OR to_regprocedure('public.claim_early_adopter_seat(uuid, uuid)') IS NULL THEN
        RAISE EXCEPTION
            '194: expected exactly one public.claim_early_adopter_seat(uuid, uuid), found % overload(s) — '
            'nothing changed', v_n;
    END IF;
    PERFORM set_config('m194.claim_src_md5',
        (SELECT md5(btrim(regexp_replace(p.prosrc, '\s+', ' ', 'g')))
           FROM pg_proc p
          WHERE p.oid = to_regprocedure('public.claim_early_adopter_seat(uuid, uuid)')),
        true);

    IF to_regclass('public.promo_batches') IS NULL
       OR NOT EXISTS (SELECT 1 FROM pg_attribute a
                       WHERE a.attrelid = 'public.payment_transactions'::regclass
                         AND a.attname = 'promo_batch_id' AND NOT a.attisdropped) THEN
        RAISE EXCEPTION '194: apply 192 first (promo_batches, payment_transactions.promo_batch_id) — nothing changed';
    END IF;

    IF to_regprocedure('public.grant_plan(uuid, text, text, uuid)') IS NULL THEN
        RAISE EXCEPTION '194: public.grant_plan(uuid, text, text, uuid) is missing — nothing changed';
    END IF;

    -- grant_store_plan writes / reads these; plpgsql would only find out at
    -- the first webhook.
    FOR v_row IN
        SELECT * FROM (VALUES
            ('user_subscriptions',   'renewal_cancelled_at'),
            ('user_subscriptions',   'renewal_failed_count'),
            ('user_subscriptions',   'redeemed_code'),
            ('user_subscriptions',   'started_at'),
            ('user_subscriptions',   'source'),
            ('payment_transactions', 'fulfilled_at'),
            ('payment_transactions', 'provider'),
            ('payment_transactions', 'initiated_by'),
            ('payment_transactions', 'period_start')
        ) c(tbl, col)
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_attribute a
                        WHERE a.attrelid = to_regclass('public.' || v_row.tbl)::oid
                          AND a.attname = v_row.col AND NOT a.attisdropped) THEN
            RAISE EXCEPTION '194: %.% is missing (120 / 132 not applied?) — nothing changed',
                v_row.tbl, v_row.col;
        END IF;
    END LOOP;

    -- CREATE OR REPLACE on a signature that does not exist CREATES a second
    -- overload — PGRST203 on every named-arg call (182 §2). Refuse instead.
    SELECT count(*) INTO v_n
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND p.proname = 'grant_store_plan';
    IF v_n > 1
       OR (v_n = 1 AND to_regprocedure('public.grant_store_plan(uuid, text, text, uuid, timestamptz)') IS NULL) THEN
        RAISE EXCEPTION
            '194: public.grant_store_plan already exists with another signature (% overload(s)) — '
            'read it live (pg_get_functiondef) before applying. Nothing changed.', v_n;
    END IF;
END $$;


-- ════════════════════════════════════════════════════════════════════════════
-- 1. payment_transactions — a store sale is a ledger row (§1.1)
-- ════════════════════════════════════════════════════════════════════════════
-- Columns bare, constraints after (ADD COLUMN IF NOT EXISTS skips a whole
-- clause, constraint included — 113 / 132 §2 / 192 §2).
ALTER TABLE public.payment_transactions
    ADD COLUMN IF NOT EXISTS livemode                      boolean NOT NULL DEFAULT true,
    ADD COLUMN IF NOT EXISTS store_transaction_id          text    NULL,
    ADD COLUMN IF NOT EXISTS store_original_transaction_id text    NULL,
    ADD COLUMN IF NOT EXISTS store_product_id              text    NULL,
    ADD COLUMN IF NOT EXISTS store_offer_ref               text    NULL,
    ADD COLUMN IF NOT EXISTS store_period_type             text    NULL,
    ADD COLUMN IF NOT EXISTS store_currency                text    NULL,
    ADD COLUMN IF NOT EXISTS store_price_local             numeric NULL;

-- The idempotency key (§1.1). Same shape as 092's idx_payment_provider_ref.
CREATE UNIQUE INDEX IF NOT EXISTS uniq_payment_store_txn
    ON public.payment_transactions (provider, store_transaction_id)
    WHERE store_transaction_id IS NOT NULL;

-- (I10) "every row of this store chain": refund and expiry handling.
CREATE INDEX IF NOT EXISTS idx_payment_store_original_txn
    ON public.payment_transactions (provider, store_original_transaction_id)
    WHERE store_original_transaction_id IS NOT NULL;

COMMENT ON INDEX public.uniq_payment_store_txn IS
    'Store-sale idempotency (194): one ledger row per (provider, store '
    'transaction id). The RevenueCat webhook inserts ON CONFLICT on this, so a '
    're-delivered event can never book a sale twice. Total only together with '
    'payment_transactions_store_txn_check (a store row must carry the id).';

-- Guarded CHECKs: added only when absent AND no row already violates them
-- (§1.1: "only if no live row violates it; the migration checks first"). The
-- ALTER above already holds ACCESS EXCLUSIVE, so no row can slip in between
-- the count and the ADD.
DO $$
DECLARE
    v_bad  BIGINT;
    v_vals TEXT;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint con
                    WHERE con.conrelid = 'public.payment_transactions'::regclass
                      AND con.conname = 'payment_transactions_provider_check') THEN
        SELECT count(*), string_agg(DISTINCT quote_literal(t.provider), ', ')
          INTO v_bad, v_vals
          FROM public.payment_transactions t
         WHERE t.provider IS NOT NULL
           AND t.provider NOT IN ('moyasar', 'apple', 'google', 'test_store');
        IF v_bad = 0 THEN
            ALTER TABLE public.payment_transactions
                ADD CONSTRAINT payment_transactions_provider_check
                CHECK (provider IS NULL OR provider IN ('moyasar', 'apple', 'google', 'test_store'));
            RAISE NOTICE '194: payment_transactions_provider_check added';
        ELSE
            RAISE WARNING
                '194: % payment_transactions row(s) carry provider % — '
                'payment_transactions_provider_check NOT added; clean them and re-run',
                v_bad, v_vals;
        END IF;
    END IF;

    -- (I3) store provider ⇔ store transaction id
    IF NOT EXISTS (SELECT 1 FROM pg_constraint con
                    WHERE con.conrelid = 'public.payment_transactions'::regclass
                      AND con.conname = 'payment_transactions_store_txn_check') THEN
        SELECT count(*) INTO v_bad
          FROM public.payment_transactions t
         WHERE COALESCE(t.provider IN ('apple', 'google', 'test_store'), false)
               <> (t.store_transaction_id IS NOT NULL);
        IF v_bad = 0 THEN
            -- COALESCE: a bare `provider IN (…)` is NULL for a NULL provider,
            -- and a NULL CHECK passes.
            ALTER TABLE public.payment_transactions
                ADD CONSTRAINT payment_transactions_store_txn_check
                CHECK (COALESCE(provider IN ('apple', 'google', 'test_store'), false)
                       = (store_transaction_id IS NOT NULL));
            RAISE NOTICE '194: payment_transactions_store_txn_check added';
        ELSE
            RAISE WARNING
                '194: % payment_transactions row(s) break "store provider ⇔ store_transaction_id" — '
                'payment_transactions_store_txn_check NOT added; fix them and re-run', v_bad;
        END IF;
    END IF;
END $$;

COMMENT ON COLUMN public.payment_transactions.provider IS
    'Who took the money: moyasar (web) | apple | google | test_store (194: the '
    'RevenueCat Test Store, never real money, livemode false). CHECKed from 194 '
    '(payment_transactions_provider_check). Only moyasar rows have receipts, '
    'VAT bookkeeping, Moyasar refunds and Moyasar renewals; the stores own all '
    'of that for their rows.';
COMMENT ON COLUMN public.payment_transactions.livemode IS
    'FALSE for Apple / Google sandbox and the RevenueCat Test Store (194): no '
    'real money moved. Revenue sums, seat claims and batch counters must filter '
    'livemode = true. Moyasar rows keep the default TRUE, as does every pre-194 '
    'row.';
COMMENT ON COLUMN public.payment_transactions.store_transaction_id IS
    'The store''s transaction id (RevenueCat transaction_id), 194. The '
    'idempotency key: UNIQUE per provider (uniq_payment_store_txn). Present iff '
    'provider is apple / google / test_store (payment_transactions_store_txn_check). '
    'Store rows never take a receipt number: assign_payment_receipt_no numbers '
    'Moyasar (and provider-less) rows only (194 A1).';
COMMENT ON COLUMN public.payment_transactions.store_original_transaction_id IS
    'First transaction of the store subscription chain (RevenueCat '
    'original_transaction_id), 194. The same across renewals and Apple upgrades '
    'within the group; new for a fresh purchase. grant_store_plan copies it onto '
    'user_subscriptions.';
COMMENT ON COLUMN public.payment_transactions.store_product_id IS
    'Store product id as RevenueCat reports it (194): Apple rayhan_pro_monthly / '
    'rayhan_pro_monthly_offer / rayhan_max_monthly / rayhan_basic_7d, Google '
    'subscriptionId:basePlanId (pro:monthly, max:monthly) or basic_7d. The '
    'backend maps it to plan_id; with store_offer_ref it maps to a '
    'store_offer_batches row.';
COMMENT ON COLUMN public.payment_transactions.store_offer_ref IS
    'The store offer used (194): ''intro'' for an Apple introductory offer, else '
    'the Apple promotional offer id or the Google offer id (= batch id, '
    'hyphenated on Google). NULL = no offer, regular price.';
COMMENT ON COLUMN public.payment_transactions.store_period_type IS
    'RevenueCat period_type verbatim (194): NORMAL | INTRO | PROMOTIONAL | TRIAL '
    '| PREPAID. No CHECK on purpose: a new upstream value must not fail the '
    'insert and put the webhook into a retry loop.';
COMMENT ON COLUMN public.payment_transactions.store_currency IS
    'Currency the customer paid in (RevenueCat currency), 194. currency stays '
    '''SAR'': amount_sar is always SAR.';
COMMENT ON COLUMN public.payment_transactions.store_price_local IS
    'RevenueCat price_in_purchased_currency, in store_currency (194). amount_sar '
    '= this when store_currency = ''SAR'', else RevenueCat''s USD price × 3.75 (the '
    'peg), rounded half-up to 2 dp. Store rows carry no VAT split, no receipt_no '
    'and no consent: Apple / Google are merchant of record.';

-- ── 1b. (A1) receipt numbers are Moyasar's only ─────────────────────────────
-- 114's live body (verified in §0 + below) with ONE added condition.
-- COALESCE keeps a provider-less row numbered exactly as today. No SECURITY
-- DEFINER / search_path / grant change: the function stays as 114 made it, and
-- nextval names its sequence fully qualified.
CREATE OR REPLACE FUNCTION public.assign_payment_receipt_no()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
BEGIN
    IF NEW.status = 'paid'
       AND NEW.receipt_no IS NULL
       AND COALESCE(NEW.provider, 'moyasar') = 'moyasar' THEN
        NEW.receipt_no := nextval('public.payment_receipt_no_seq');
    END IF;
    RETURN NEW;
END;
$function$;

-- The body replaced above must have been 114's (prod, read 2026-10-28) or this
-- file's own (a re-run). Anything else is drift: abort, which rolls the
-- replace back.
DO $$
DECLARE
    v_old TEXT := current_setting('m194.receipt_src_md5', true);
    v_new TEXT;
BEGIN
    IF v_old IS NULL OR v_old = '' THEN
        RAISE EXCEPTION '194: the §0 snapshot of assign_payment_receipt_no is missing — run the file whole';
    END IF;
    SELECT btrim(regexp_replace(p.prosrc, '\s+', ' ', 'g')) INTO v_new
      FROM pg_proc p
     WHERE p.oid = to_regprocedure('public.assign_payment_receipt_no()');
    IF v_old NOT IN (
           md5('BEGIN IF NEW.status = ''paid'' AND NEW.receipt_no IS NULL THEN '
               'NEW.receipt_no := nextval(''public.payment_receipt_no_seq''); '
               'END IF; RETURN NEW; END;'),
           md5(v_new)) THEN
        RAISE EXCEPTION
            '194: assign_payment_receipt_no on prod was neither 114''s body nor 194''s — '
            'read it live (pg_get_functiondef) and reconcile. Nothing changed.';
    END IF;
END $$;

COMMENT ON FUNCTION public.assign_payment_receipt_no() IS
    'trg_payment_receipt_no (BEFORE UPDATE OF status): stamps the next '
    'payment_receipt_no_seq value on the transition to ''paid'' (114). From 194 '
    'only for provider moyasar (or NULL): Apple / Google / Test Store rows are '
    'invoiced by the store and must not consume the hole-free series (117). '
    'Fires on UPDATE only, so a row INSERTed paid is never numbered by it.';

-- ── 1c. (A2) the renewal double-charge guard is Moyasar's ───────────────────
-- 132's index with one more predicate term. Built under a temp name, then the
-- old one is dropped and the new one renamed, all under the ACCESS EXCLUSIVE
-- lock §1 already holds (~100 rows, so a plain build is fine). The new
-- predicate is the old one AND one more term, so its row set is a subset of
-- the old one's and the build cannot hit a duplicate.
DO $$
DECLARE
    v_def  TEXT;
    v_pred TEXT;
BEGIN
    SELECT pg_get_indexdef(i.indexrelid), pg_get_expr(i.indpred, i.indrelid)
      INTO v_def, v_pred
      FROM pg_index i
      JOIN pg_class c ON c.oid = i.indexrelid
     WHERE i.indrelid = 'public.payment_transactions'::regclass
       AND c.relname = 'uniq_payment_renewal_period';
    IF NOT FOUND THEN
        RAISE EXCEPTION '194: uniq_payment_renewal_period is missing (132 not applied?) — nothing changed';
    END IF;

    IF v_pred LIKE '%provider%' THEN
        RAISE NOTICE '194: uniq_payment_renewal_period is already scoped by provider — kept (%)', v_pred;
    ELSE
        IF v_def NOT LIKE 'CREATE UNIQUE INDEX %(user_id, plan_id, period_start)%'
           OR v_pred NOT LIKE '%initiated_by = ''renewal''%'
           OR v_pred NOT LIKE '%status <> ''failed''%'
           OR v_pred NOT LIKE '%user_id IS NOT NULL%'
           OR v_pred NOT LIKE '%period_start IS NOT NULL%' THEN
            RAISE EXCEPTION
                '194: uniq_payment_renewal_period is not 132''s (%) — read it live and reconcile. '
                'Nothing changed.', v_def;
        END IF;

        DROP INDEX IF EXISTS public.uniq_payment_renewal_period_194;
        CREATE UNIQUE INDEX uniq_payment_renewal_period_194
            ON public.payment_transactions (user_id, plan_id, period_start)
            WHERE initiated_by = 'renewal'
              AND status <> 'failed'
              AND user_id IS NOT NULL
              AND period_start IS NOT NULL
              AND COALESCE(provider, 'moyasar') = 'moyasar';
        DROP INDEX public.uniq_payment_renewal_period;
        ALTER INDEX public.uniq_payment_renewal_period_194 RENAME TO uniq_payment_renewal_period;
        RAISE NOTICE '194: uniq_payment_renewal_period rebuilt, scoped to Moyasar';
    END IF;
END $$;

-- A rebuilt index is a new object: its comment is set here every run.
COMMENT ON INDEX public.uniq_payment_renewal_period IS
    'THE double-charge guard (132; scoped to Moyasar by 194 A2). At most ONE '
    'non-failed MOYASAR renewal charge per (user, plan, period_start), where '
    'period_start is the subscription''s expires_at at selection time. Two '
    'scheduler ticks, a mid-run redeploy or a scaled-out backend cannot charge '
    'the same period twice: the second INSERT raises 23505. Only status = '
    '''failed'' releases the slot. Store renewal rows (provider apple / google / '
    'test_store, period_start = purchased_at) are outside it; '
    'uniq_payment_store_txn deduplicates them. COALESCE keeps a provider-less '
    'row inside, as before. Depends on payment_transactions_renewal_period_check '
    'to be total.';


-- ════════════════════════════════════════════════════════════════════════════
-- 2. user_subscriptions — which store chain the running plan belongs to (§1.2)
-- ════════════════════════════════════════════════════════════════════════════
-- No source CHECK (spec §1.2): source simply gains apple / google /
-- test_store. renewal_service selects source = 'payment' only, and
-- idx_user_subscriptions_renewal_due (132) is partial on it, so a store row
-- never enters the Moyasar renewal queue.
ALTER TABLE public.user_subscriptions
    ADD COLUMN IF NOT EXISTS store_product_id              text        NULL,
    ADD COLUMN IF NOT EXISTS store_original_transaction_id text        NULL,
    ADD COLUMN IF NOT EXISTS store_billing_issue_at        timestamptz NULL;

COMMENT ON COLUMN public.user_subscriptions.source IS
    'What assigned the running plan: signup | code | manual | payment (Moyasar '
    '— the ONLY source the renewal engine charges) | apple | google | test_store '
    '(194: store-billed; expiry comes from the store via grant_store_plan, '
    'Moyasar never renews it, web checkout / cancel refuse while it runs). No '
    'CHECK, deliberately (spec 08 §1.2).';
COMMENT ON COLUMN public.user_subscriptions.store_product_id IS
    'Store product of the running plan (194), set by grant_store_plan from the '
    'payment row. Meaningful ONLY while source is apple / google / test_store: '
    'grant_plan (web, codes, store Basic) never touches it, so afterwards it can '
    'name an OLD chain. Before acting on a store event, match source, plan_id '
    'AND store_original_transaction_id.';
COMMENT ON COLUMN public.user_subscriptions.store_original_transaction_id IS
    'The store chain (original transaction id) the running plan belongs to '
    '(194), from the granting payment. grant_store_plan keeps started_at while '
    'the same plan on the same chain is still running. EXPIRATION / CANCELLATION '
    '/ BILLING_ISSUE act only when the event''s chain matches. Same staleness '
    'caveat as store_product_id.';
COMMENT ON COLUMN public.user_subscriptions.store_billing_issue_at IS
    'Set by a RevenueCat BILLING_ISSUE (194): the store could not charge the '
    'renewal, so app and web show the update-payment line. Never changes access '
    '(expires_at decides). Cleared by grant_store_plan, i.e. the next successful '
    'renewal or purchase.';


-- ════════════════════════════════════════════════════════════════════════════
-- 2b. (A4) users.purchases_user_id — the opaque RevenueCat app user id (M1)
-- ════════════════════════════════════════════════════════════════════════════
-- Three steps so a re-run, or a column that already exists half-made,
-- converges. The ADD's volatile default gives every existing row its own value
-- in the rewrite (no triggers fire). The default is re-set in case the column
-- pre-existed without it. The UPDATE finds NULLs only in that case (and then
-- fires users' BEFORE UPDATE updated_at trigger on those rows only). Then NOT
-- NULL is set.
ALTER TABLE public.users
    ADD COLUMN IF NOT EXISTS purchases_user_id uuid NULL DEFAULT gen_random_uuid();

ALTER TABLE public.users
    ALTER COLUMN purchases_user_id SET DEFAULT gen_random_uuid();

UPDATE public.users u
   SET purchases_user_id = gen_random_uuid()
 WHERE u.purchases_user_id IS NULL;

ALTER TABLE public.users
    ALTER COLUMN purchases_user_id SET NOT NULL;

-- UNIQUE, added only when absent (a constraint or a relation of that name).
-- Two users can never share a RevenueCat customer.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint con
                    WHERE con.conrelid = 'public.users'::regclass
                      AND con.conname = 'users_purchases_user_id_key')
       AND to_regclass('public.users_purchases_user_id_key') IS NULL THEN
        ALTER TABLE public.users
            ADD CONSTRAINT users_purchases_user_id_key UNIQUE (purchases_user_id);
        RAISE NOTICE '194: users_purchases_user_id_key added';
    END IF;
END $$;

-- No grant change: public.users has no column-level grants. authenticated's
-- table-level SELECT (166) under users_select_own already shows a user their
-- own row only, this column included (see A4 in the header).

COMMENT ON COLUMN public.users.purchases_user_id IS
    'Opaque per-user id handed to RevenueCat as the App User ID (194, security '
    'review M1), instead of users.user_id, which also appears in email '
    'unsubscribe links. Random, UNIQUE, never derived from anything. Returned to '
    'the app ONLY by /auth/me (for Purchases.logIn). Never put it in URLs, '
    'emails or logs. The RevenueCat webhook resolves users ONLY by this column '
    '(app_user_id, then original_app_user_id, then aliases, each matched against '
    'it), never by user_id or email. Do not rotate it: RevenueCat customers and '
    'their purchase history are keyed on it.';


-- ════════════════════════════════════════════════════════════════════════════
-- 3. store_offer_batches — which store offer sells which seat batch (§1.3)
-- ════════════════════════════════════════════════════════════════════════════
-- A new table, so its constraints sit inline. §7 checks every one of them by
-- name, so a pre-existing table of the same name that lacks one fails the run.
CREATE TABLE IF NOT EXISTS public.store_offer_batches (
    id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    store       text        NOT NULL,
    product_id  text        NOT NULL,
    offer_kind  text        NOT NULL,
    offer_ref   text        NOT NULL,
    batch_id    text        NOT NULL,
    valid_from  timestamptz NOT NULL DEFAULT now(),
    valid_to    timestamptz NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT store_offer_batches_batch_id_fkey
        FOREIGN KEY (batch_id) REFERENCES public.promo_batches(batch_id),
    CONSTRAINT store_offer_batches_store_check
        CHECK (store IN ('apple', 'google')),
    CONSTRAINT store_offer_batches_offer_kind_check
        CHECK (offer_kind IN ('intro', 'promotional', 'developer_offer')),
    -- (I2) Apple: intro + promotional offers; Google: developer-determined only
    CONSTRAINT store_offer_batches_store_kind_check
        CHECK ((store = 'apple'  AND offer_kind IN ('intro', 'promotional'))
            OR (store = 'google' AND offer_kind = 'developer_offer')),
    -- (I2) an Apple intro has no id of its own
    CONSTRAINT store_offer_batches_intro_ref_check
        CHECK (offer_kind <> 'intro' OR offer_ref = 'intro'),
    CONSTRAINT store_offer_batches_window_check
        CHECK (valid_to IS NULL OR valid_to > valid_from)
);

-- One live mapping per store offer (§1.3).
CREATE UNIQUE INDEX IF NOT EXISTS uniq_store_offer_batches_live_offer
    ON public.store_offer_batches (store, product_id, offer_kind, offer_ref)
    WHERE valid_to IS NULL;

-- One live intro per product (§1.3; also implied by the index above + I2).
CREATE UNIQUE INDEX IF NOT EXISTS uniq_store_offer_batches_live_intro
    ON public.store_offer_batches (store, product_id)
    WHERE offer_kind = 'intro' AND valid_to IS NULL;

-- FK index (project rule); also "every store offer that ever sold batch X".
CREATE INDEX IF NOT EXISTS idx_store_offer_batches_batch
    ON public.store_offer_batches (batch_id);

-- RLS on, NO policies, service_role only — promo_batches' posture (192 §1):
-- the mapping exposes the batch structure, which is never disclosed.
ALTER TABLE public.store_offer_batches ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.store_offer_batches FROM PUBLIC;
REVOKE ALL ON TABLE public.store_offer_batches FROM anon;
REVOKE ALL ON TABLE public.store_offer_batches FROM authenticated;
GRANT  ALL ON TABLE public.store_offer_batches TO service_role;

-- The identity sequence: 118 cleared default TABLE grants only, so sequences
-- in public are still born with Supabase's blanket grants.
DO $$
DECLARE
    v_seq TEXT := pg_get_serial_sequence('public.store_offer_batches', 'id');
BEGIN
    IF v_seq IS NULL THEN
        RAISE EXCEPTION '194: store_offer_batches.id has no identity sequence';
    END IF;
    EXECUTE format('REVOKE ALL ON SEQUENCE %s FROM PUBLIC, anon, authenticated', v_seq);
    EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE %s TO service_role', v_seq);
END $$;

-- The seed (§1.3, owner naming: Apple promotional offer id = batch id, Google
-- offer id = batch id with hyphens, Apple intro offer_ref = 'intro').
-- (I1) Never re-inserts a mapping it ever held, and never fights a live row
-- that already holds the offer key (after a rollover, that row is the truth).
INSERT INTO public.store_offer_batches (store, product_id, offer_kind, offer_ref, batch_id)
SELECT v.store, v.product_id, v.offer_kind, v.offer_ref, v.batch_id
  FROM (VALUES
        ('apple',  'rayhan_pro_monthly',       'intro',           'intro',    'pro_t2_a'),
        ('apple',  'rayhan_pro_monthly',       'promotional',     'pro_t2_a', 'pro_t2_a'),
        ('apple',  'rayhan_pro_monthly_offer', 'intro',           'intro',    'pro_t1_a'),
        ('apple',  'rayhan_pro_monthly_offer', 'promotional',     'pro_t1_a', 'pro_t1_a'),
        ('apple',  'rayhan_max_monthly',       'intro',           'intro',    'max_t1_a'),
        ('apple',  'rayhan_max_monthly',       'promotional',     'max_t1_a', 'max_t1_a'),
        ('apple',  'rayhan_max_monthly',       'promotional',     'max_t2_a', 'max_t2_a'),
        ('google', 'pro:monthly',              'developer_offer', 'pro-t1-a', 'pro_t1_a'),
        ('google', 'pro:monthly',              'developer_offer', 'pro-t2-a', 'pro_t2_a'),
        ('google', 'max:monthly',              'developer_offer', 'max-t1-a', 'max_t1_a'),
        ('google', 'max:monthly',              'developer_offer', 'max-t2-a', 'max_t2_a')
       ) v(store, product_id, offer_kind, offer_ref, batch_id)
 WHERE NOT EXISTS (
        SELECT 1
          FROM public.store_offer_batches o
         WHERE o.store      = v.store
           AND o.product_id = v.product_id
           AND o.offer_kind = v.offer_kind
           AND o.offer_ref  = v.offer_ref
           AND (o.valid_to IS NULL OR o.batch_id = v.batch_id));

COMMENT ON TABLE public.store_offer_batches IS
    'Which store offer sells which seat batch, with history (194, spec 08 '
    '§1.3). One row per (store, product, offer) per sale window [valid_from, '
    'valid_to); valid_to NULL = on sale now. A webhook maps a discounted '
    'purchase to the row whose window contains purchased_at, so a late webhook '
    'still finds the batch that was on sale. ROLLOVER (owner O4, manual, the day '
    'promo.batch_near_full fires; scripts/store/rollover_batch.py): in ONE '
    'transaction, UPDATE … SET valid_to = now() on the filled batch''s live rows '
    'and INSERT the next batch''s rows. Never DELETE (history). No test_store '
    'rows: the RevenueCat Test Store has no offers. RLS on, no policies, '
    'service_role only — the batch structure is never disclosed.';
COMMENT ON COLUMN public.store_offer_batches.store IS
    'apple | google. Apple sells intro + promotional offers, Google only '
    'developer-determined ones (store_offer_batches_store_kind_check).';
COMMENT ON COLUMN public.store_offer_batches.product_id IS
    'Store product id as RevenueCat reports it: Apple rayhan_* ids, Google '
    'subscriptionId:basePlanId (pro:monthly). Permanent once created in the '
    'store.';
COMMENT ON COLUMN public.store_offer_batches.offer_kind IS
    'intro (Apple introductory offer, one live per product, once per Apple ID '
    'per group) | promotional (Apple, for lapsed users and switchers) | '
    'developer_offer (Google; the backend decides eligibility, Google checks '
    'nothing).';
COMMENT ON COLUMN public.store_offer_batches.offer_ref IS
    'Opaque store offer id: the literal ''intro'' for an Apple intro, else the '
    'Apple promotional offer id (= batch_id) or the Google offer id (= batch_id '
    'hyphenated). Safe to send to the app; the batch_id is not.';
COMMENT ON COLUMN public.store_offer_batches.batch_id IS
    'The promo_batches row this offer sells. The seat claim and the frozen '
    'terms come from that batch, exactly as for a web sale.';
COMMENT ON COLUMN public.store_offer_batches.valid_from IS
    'Start of the sale window (inclusive).';
COMMENT ON COLUMN public.store_offer_batches.valid_to IS
    'End of the sale window (exclusive). NULL = live. Set by a rollover, never '
    'cleared.';
COMMENT ON COLUMN public.store_offer_batches.created_at IS
    'When the row was written (valid_from may be set explicitly; this cannot).';


-- ════════════════════════════════════════════════════════════════════════════
-- 4. revenuecat_events — webhook idempotency + audit, no body (§1.4)
-- ════════════════════════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS public.revenuecat_events (
    event_id      text        PRIMARY KEY,
    event_type    text        NOT NULL,
    app_user_id   text        NULL,
    user_id       uuid        NULL,
    store         text        NULL,
    environment   text        NULL,
    product_id    text        NULL,
    received_at   timestamptz NOT NULL DEFAULT now(),
    processed_at  timestamptz NULL,
    outcome       text        NULL,
    payment_id    uuid        NULL,
    CONSTRAINT revenuecat_events_user_id_fkey
        FOREIGN KEY (user_id) REFERENCES public.users(user_id) ON DELETE SET NULL,
    -- Payments are never deleted (117), so NO ACTION never blocks anything.
    CONSTRAINT revenuecat_events_payment_id_fkey
        FOREIGN KEY (payment_id) REFERENCES public.payment_transactions(payment_id)
);

CREATE INDEX IF NOT EXISTS idx_revenuecat_events_user
    ON public.revenuecat_events (user_id)
    WHERE user_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_revenuecat_events_payment
    ON public.revenuecat_events (payment_id)
    WHERE payment_id IS NOT NULL;

-- Operator queue: events received but never finished (a crash mid-event).
CREATE INDEX IF NOT EXISTS idx_revenuecat_events_unprocessed
    ON public.revenuecat_events (received_at)
    WHERE processed_at IS NULL;

ALTER TABLE public.revenuecat_events ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.revenuecat_events FROM PUBLIC;
REVOKE ALL ON TABLE public.revenuecat_events FROM anon;
REVOKE ALL ON TABLE public.revenuecat_events FROM authenticated;
GRANT  ALL ON TABLE public.revenuecat_events TO service_role;

COMMENT ON TABLE public.revenuecat_events IS
    'One row per RevenueCat webhook event (194, spec 08 §1.4): the idempotency '
    'gate (INSERT … ON CONFLICT DO NOTHING) and the audit trail. Deliberately NO '
    'body: never the raw payload, receipts, tokens or subscriber attributes '
    '(PDPL). An existing row with processed_at NULL is an event that failed '
    'mid-way and must be processed again on the retry, not skipped. RLS on, no '
    'policies, service_role only.';
COMMENT ON COLUMN public.revenuecat_events.event_id IS
    'RevenueCat event.id: the idempotency key.';
COMMENT ON COLUMN public.revenuecat_events.event_type IS
    'RevenueCat event.type verbatim (INITIAL_PURCHASE, RENEWAL, CANCELLATION, '
    '…). No CHECK: new upstream types must not 5xx.';
COMMENT ON COLUMN public.revenuecat_events.app_user_id IS
    'As sent: our users.purchases_user_id as text for a signed-in app (the '
    'opaque id, 194 A4 — never users.user_id, never an email), a '
    '$RCAnonymousID otherwise.';
COMMENT ON COLUMN public.revenuecat_events.user_id IS
    'The resolved account, matched ONLY on users.purchases_user_id '
    '(app_user_id → original_app_user_id → aliases), NULL '
    'when unknown / anonymous (outcome unknown_user).';
COMMENT ON COLUMN public.revenuecat_events.store IS
    'RevenueCat store verbatim: APP_STORE | PLAY_STORE | TEST_STORE | ….';
COMMENT ON COLUMN public.revenuecat_events.environment IS
    'RevenueCat environment verbatim: PRODUCTION | SANDBOX. livemode = '
    'PRODUCTION and not TEST_STORE.';
COMMENT ON COLUMN public.revenuecat_events.product_id IS
    'The event''s product id, for audit and the unknown_product outcome.';
COMMENT ON COLUMN public.revenuecat_events.received_at IS
    'First delivery (retries hit the conflict and keep this).';
COMMENT ON COLUMN public.revenuecat_events.processed_at IS
    'When the handler finished. NULL = not finished: process again on retry.';
COMMENT ON COLUMN public.revenuecat_events.outcome IS
    'The handler''s verdict, free text: granted, renewed, refunded, cancelled, '
    'unknown_user, unknown_product, ignored_store, no_change, ….';
COMMENT ON COLUMN public.revenuecat_events.payment_id IS
    'The ledger row this event created or acted on, if any.';


-- ════════════════════════════════════════════════════════════════════════════
-- 5. store_crossover_refunds — web → app refunds, B5 (§1.5)
-- ════════════════════════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS public.store_crossover_refunds (
    id                uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id           uuid          NULL,
    store_payment_id  uuid          NOT NULL,
    web_payment_id    uuid          NULL,
    amount_sar        numeric(10,2) NOT NULL,
    status            text          NOT NULL DEFAULT 'pending',
    reason            text          NULL,
    provider_ref      text          NULL,
    created_at        timestamptz   NOT NULL DEFAULT now(),
    decided_at        timestamptz   NULL,
    CONSTRAINT store_crossover_refunds_user_id_fkey
        FOREIGN KEY (user_id) REFERENCES public.users(user_id) ON DELETE SET NULL,
    CONSTRAINT store_crossover_refunds_store_payment_id_fkey
        FOREIGN KEY (store_payment_id) REFERENCES public.payment_transactions(payment_id),
    CONSTRAINT store_crossover_refunds_web_payment_id_fkey
        FOREIGN KEY (web_payment_id) REFERENCES public.payment_transactions(payment_id),
    -- one decision per store sale: a re-delivered INITIAL_PURCHASE can never
    -- refund the web plan twice
    CONSTRAINT store_crossover_refunds_store_payment_id_key UNIQUE (store_payment_id),
    CONSTRAINT store_crossover_refunds_amount_sar_check CHECK (amount_sar >= 0),
    CONSTRAINT store_crossover_refunds_status_check
        CHECK (status IN ('pending', 'refunded', 'skipped', 'failed'))
);

CREATE INDEX IF NOT EXISTS idx_store_crossover_refunds_user
    ON public.store_crossover_refunds (user_id)
    WHERE user_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_store_crossover_refunds_web_payment
    ON public.store_crossover_refunds (web_payment_id)
    WHERE web_payment_id IS NOT NULL;

-- Operator queue: crossovers recorded but not refunded (auto-refund off).
CREATE INDEX IF NOT EXISTS idx_store_crossover_refunds_pending
    ON public.store_crossover_refunds (created_at)
    WHERE status = 'pending';

ALTER TABLE public.store_crossover_refunds ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.store_crossover_refunds FROM PUBLIC;
REVOKE ALL ON TABLE public.store_crossover_refunds FROM anon;
REVOKE ALL ON TABLE public.store_crossover_refunds FROM authenticated;
GRANT  ALL ON TABLE public.store_crossover_refunds TO service_role;

COMMENT ON TABLE public.store_crossover_refunds IS
    'Web → app crossover refunds (194, spec 08 §2.2-7, B5). When a live store '
    'purchase replaces a running Moyasar plan, the unused web value is recorded '
    'here as pending; only with STORE_CROSSOVER_AUTO_REFUND is it refunded '
    'through Moyasar. One row per store sale (UNIQUE store_payment_id). RLS on, '
    'no policies, service_role only.';
COMMENT ON COLUMN public.store_crossover_refunds.user_id IS
    'The account; SET NULL on account deletion (the money record stays).';
COMMENT ON COLUMN public.store_crossover_refunds.store_payment_id IS
    'The store sale that replaced the web plan (the INITIAL_PURCHASE row).';
COMMENT ON COLUMN public.store_crossover_refunds.web_payment_id IS
    'The Moyasar payment funding the replaced web term, the one refunded. NULL '
    'if none could be identified.';
COMMENT ON COLUMN public.store_crossover_refunds.amount_sar IS
    'Unused web value: remaining-days ratio × the cash basis, computed by the '
    'web credit helpers (_upgrade_credit / _funding_payment_cash), never '
    're-implemented.';
COMMENT ON COLUMN public.store_crossover_refunds.status IS
    'pending (recorded, not refunded: the default, and the steady state with '
    'auto-refund off) | refunded | skipped (nothing owed, or decided not to) | '
    'failed (Moyasar refused: retry or refund by hand).';
COMMENT ON COLUMN public.store_crossover_refunds.reason IS
    'Why skipped / failed, or the operator''s note. No card data.';
COMMENT ON COLUMN public.store_crossover_refunds.provider_ref IS
    'Moyasar refund reference when refunded.';
COMMENT ON COLUMN public.store_crossover_refunds.decided_at IS
    'When the status left pending.';


-- ════════════════════════════════════════════════════════════════════════════
-- 6. grant_store_plan — the store-billed grant (§1.6)
-- ════════════════════════════════════════════════════════════════════════════
-- ⚠ RETURNS TABLE columns (plan_id, name_ar, expires_at) are plpgsql
--   variables and share names with user_subscriptions / plans columns: every
--   column reference in an expression below is table-qualified, or it is
--   ambiguous (42702). Target lists (INSERT columns, SET targets) are not
--   expressions and are safe.
CREATE OR REPLACE FUNCTION public.grant_store_plan(
    p_user_id    uuid,
    p_plan_id    text,
    p_source     text,
    p_payment_id uuid,
    p_expires_at timestamptz
)
RETURNS TABLE(plan_id text, name_ar text, expires_at timestamp with time zone)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'public'
AS $function$
DECLARE
    v_name_ar  TEXT;
    v_pay      RECORD;
    v_cur      RECORD;
    v_started  TIMESTAMPTZ := now();
BEGIN
    IF p_source IS NULL OR p_source NOT IN ('apple', 'google', 'test_store') THEN
        RAISE EXCEPTION 'store_source_invalid';
    END IF;

    SELECT p.name_ar INTO v_name_ar FROM public.plans p WHERE p.plan_id = p_plan_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'plan_unknown';
    END IF;

    -- A store grant is always payment-backed (the webhook inserts the row
    -- first). Same checks as grant_plan, plus the provider.
    IF p_payment_id IS NULL THEN
        RAISE EXCEPTION 'payment_not_found';
    END IF;

    SELECT t.user_id, t.plan_id, t.provider, t.status, t.fulfilled_at,
           t.store_product_id, t.store_original_transaction_id
      INTO v_pay
      FROM public.payment_transactions t
     WHERE t.payment_id = p_payment_id
       FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'payment_not_found';
    END IF;
    -- (I4) IS DISTINCT FROM: a payment whose user was SET NULL never matches.
    IF v_pay.user_id IS DISTINCT FROM p_user_id
       OR v_pay.plan_id IS DISTINCT FROM p_plan_id
       OR v_pay.provider IS DISTINCT FROM p_source THEN
        RAISE EXCEPTION 'payment_mismatch';
    END IF;
    IF v_pay.status IS DISTINCT FROM 'paid' THEN
        RAISE EXCEPTION 'payment_not_paid';
    END IF;
    IF v_pay.fulfilled_at IS NOT NULL THEN
        -- Webhook retry: already applied; return the current state unchanged.
        RETURN QUERY
            SELECT s.plan_id,
                   (SELECT p.name_ar FROM public.plans p WHERE p.plan_id = s.plan_id),
                   s.expires_at
              FROM public.user_subscriptions s
             WHERE s.user_id = p_user_id;
        RETURN;
    END IF;

    -- (I4) Checked after the retry answer on purpose. The store's expiry may be
    -- up to a day in the past (a late event); older, NULL or infinite is a bug.
    IF p_expires_at IS NULL
       OR NOT isfinite(p_expires_at)
       OR p_expires_at <= now() - interval '1 day' THEN
        RAISE EXCEPTION 'store_expiry_invalid';
    END IF;

    SELECT s.plan_id, s.source, s.started_at, s.expires_at,
           s.store_original_transaction_id
      INTO v_cur
      FROM public.user_subscriptions s
     WHERE s.user_id = p_user_id
       FOR UPDATE;

    -- (I5) Same plan on the same store chain, still running → same continuous
    -- term (a renewal). Anything else opens a fresh term from now().
    IF FOUND
       AND v_cur.plan_id = p_plan_id
       AND v_cur.source = p_source
       AND v_cur.expires_at IS NOT NULL AND v_cur.expires_at > now()
       AND v_pay.store_original_transaction_id IS NOT NULL
       AND v_cur.store_original_transaction_id = v_pay.store_original_transaction_id THEN
        v_started := v_cur.started_at;
    END IF;

    INSERT INTO public.user_subscriptions
        (user_id, plan_id, source, started_at, expires_at, redeemed_code,
         store_product_id, store_original_transaction_id,
         store_billing_issue_at, renewal_cancelled_at)
    VALUES
        (p_user_id, p_plan_id, p_source, v_started, p_expires_at, NULL,
         v_pay.store_product_id, v_pay.store_original_transaction_id,
         NULL, NULL)
    ON CONFLICT (user_id) DO UPDATE SET
        plan_id                       = EXCLUDED.plan_id,
        source                        = EXCLUDED.source,
        started_at                    = EXCLUDED.started_at,
        expires_at                    = EXCLUDED.expires_at,
        redeemed_code                 = NULL,
        store_product_id              = EXCLUDED.store_product_id,
        store_original_transaction_id = EXCLUDED.store_original_transaction_id,
        store_billing_issue_at        = NULL,   -- a successful charge ends the issue
        renewal_cancelled_at          = NULL,   -- buying again is re-opting in (120)
        renewal_failed_count          = 0,      -- (I7) 132: reset on any paid grant
        updated_at                    = now();

    -- (I6) THE TRIGGER TRAP: trg_user_subscriptions_assignment (BEFORE UPDATE
    -- OF plan_id) has just re-stamped expires_at = now() + duration if the
    -- plan changed. Write the store's expiry again, ALONE: a statement that
    -- does not name plan_id does not fire the trigger.
    UPDATE public.user_subscriptions s
       SET expires_at = p_expires_at,
           updated_at = now()
     WHERE s.user_id = p_user_id
       AND s.expires_at IS DISTINCT FROM p_expires_at;

    -- status is not written, so trg_payment_receipt_no (UPDATE OF status)
    -- does not fire.
    UPDATE public.payment_transactions t
       SET fulfilled_at = now(),
           updated_at   = now()
     WHERE t.payment_id = p_payment_id;

    RETURN QUERY SELECT p_plan_id, v_name_ar, p_expires_at;
END;
$function$;

COMMENT ON FUNCTION public.grant_store_plan(uuid, text, text, uuid, timestamptz) IS
    'The store-billed grant (194, spec 08 §1.6): the RevenueCat webhook''s grant '
    'for a Pro / Max store SUBSCRIPTION. Same RETURNS and raise codes as '
    'grant_plan (plan_unknown, payment_not_found, payment_mismatch, '
    'payment_not_paid; a fulfilled payment returns the current row, so retries '
    'are no-ops), plus store_source_invalid (p_source not apple / google / '
    'test_store) and store_expiry_invalid (NULL, infinite, or more than a day in '
    'the past; checked after the retry answer). The payment''s provider must '
    'equal p_source. expires_at = p_expires_at, the STORE''s expiry, never now() '
    '+ duration. started_at is kept only while the same plan on the same store '
    'chain (store_original_transaction_id) is still running. Stamps '
    'store_product_id / store_original_transaction_id from the payment; clears '
    'store_billing_issue_at, renewal_cancelled_at and redeemed_code; resets '
    'renewal_failed_count. Basic (non-renewing) uses grant_plan with the store '
    'source instead. Service-role only.';

-- No internal authorization: like grant_plan (092), it must never be callable
-- through PostgREST by end users.
REVOKE EXECUTE ON FUNCTION public.grant_store_plan(uuid, text, text, uuid, timestamptz)
    FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION public.grant_store_plan(uuid, text, text, uuid, timestamptz)
    TO service_role;


-- ════════════════════════════════════════════════════════════════════════════
-- 6b. (A3) claim_early_adopter_seat — 192 §6.7 verbatim + the livemode wall
-- ════════════════════════════════════════════════════════════════════════════
-- The ONLY differences from 192_promo_price_tiers.sql §6.7 (lines 1124–1473):
--   1. `, t.livemode` appended to the v_pay select list;
--   2. the "-- 194:" block right after idempotency key 1.
-- The check below this function proves that removing exactly those two edits
-- gives back the body that was live before this file ran. A future edit to
-- this copy must keep that true, or update the check with it.
CREATE OR REPLACE FUNCTION public.claim_early_adopter_seat(p_user_id uuid, p_payment_id uuid)
 RETURNS TABLE(seat_id uuid, promo_ends_at timestamp with time zone, over_capacity boolean, action text)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $function$
DECLARE
    v_pay      RECORD;
    v_plan     RECORD;
    v_camp     RECORD;
    v_seat     RECORD;
    v_batch    RECORD;
    v_held     RECORD;
    v_has_held BOOLEAN := false;
    v_live     INTEGER;
    v_over     BOOLEAN := false;
    v_gross    NUMERIC;
    v_at       TIMESTAMPTZ;
    v_ends     TIMESTAMPTZ;
    v_id       UUID;
    v_v2       BOOLEAN;
    v_v2_at    TIMESTAMPTZ;
    v_price    NUMERIC;
    v_months   INTEGER;
    v_raw_sar  TEXT;
    v_raw_mon  TEXT;
BEGIN
    -- ⚠ FIRST, same key as 138 — every writer of the seat table takes it.
    PERFORM pg_advisory_xact_lock(hashtext('early_adopter_seats')::bigint);

    SELECT t.user_id, t.plan_id, t.paid_at, t.amount_sar, t.upgrade_credit_sar,
           t.promo_batch_id, t.created_at, t.intro_offer_terms, t.livemode
      INTO v_pay
      FROM public.payment_transactions t
     WHERE t.payment_id = p_payment_id;

    IF NOT FOUND THEN
        RAISE NOTICE 'claim_early_adopter_seat: payment % not found', p_payment_id;
        RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'payment_not_found'::text;
        RETURN;
    END IF;

    -- Idempotency key 1: this exact payment (both paths).
    SELECT s.seat_id AS id, s.promo_ends_at AS ends, s.over_capacity AS over_cap
      INTO v_seat
      FROM public.early_adopter_seats s
     WHERE s.payment_id = p_payment_id;

    IF FOUND THEN
        RETURN QUERY SELECT v_seat.id, v_seat.ends, v_seat.over_cap, 'already_claimed'::text;
        RETURN;
    END IF;

    -- 194: a payment that moved no real money (store sandbox / RevenueCat Test
    -- Store, livemode false) never takes a seat. After key 1 on purpose: a seat
    -- this payment already holds is still reported, never hidden.
    IF v_pay.livemode IS FALSE THEN
        RAISE NOTICE 'claim_early_adopter_seat: payment % is not live (livemode false) — no seat', p_payment_id;
        RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'plan_not_eligible'::text;
        RETURN;
    END IF;

    IF p_user_id IS NULL OR (v_pay.user_id IS NOT NULL AND v_pay.user_id <> p_user_id) THEN
        RAISE NOTICE 'claim_early_adopter_seat: user mismatch (arg=%, payment=%)',
                     p_user_id, v_pay.user_id;
        RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'user_mismatch'::text;
        RETURN;
    END IF;

    -- ══ v2: the payment was priced from a batch (192) ══════════════════════
    IF v_pay.promo_batch_id IS NOT NULL THEN
        SELECT b.batch_id AS bid, b.plan_id AS bplan, b.price_tier AS btier,
               b.price_sar AS bprice, b.months AS bmonths, b.seat_limit AS blimit
          INTO v_batch
          FROM public.promo_batches b
         WHERE b.batch_id = v_pay.promo_batch_id;

        IF NOT FOUND THEN                     -- unreachable while the FK stands
            RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'plan_not_eligible'::text;
            RETURN;
        END IF;
        IF v_batch.bplan IS DISTINCT FROM v_pay.plan_id THEN
            RAISE WARNING
                'claim_early_adopter_seat: payment % is for plan % but carries batch % '
                '(plan %) — no seat. Checkout bug: the stamped batch must be the one '
                'promo_quote returned for this plan.',
                p_payment_id, v_pay.plan_id, v_batch.bid, v_batch.bplan;
            RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'plan_not_eligible'::text;
            RETURN;
        END IF;

        -- (V1) THE QUOTED TERMS, not the batch row's current ones. Checkout
        -- stamps intro_offer_terms {"offer_sar", "offer_months"} on every batch
        -- sale; an operator may edit the batch between checkout and settlement
        -- (the plan's whole point is that batches change by UPDATE), and the
        -- customer bought what was on the screen. The batch row is only the
        -- fallback for a payment that carries no terms. Parsed defensively — a
        -- cast error here would 500 the webhook with the money already in.
        v_raw_sar := v_pay.intro_offer_terms ->> 'offer_sar';
        v_raw_mon := v_pay.intro_offer_terms ->> 'offer_months';

        IF v_raw_sar ~ '^[0-9]+(\.[0-9]+)?$' THEN
            v_price := round(v_raw_sar::numeric, 2);
        ELSE
            IF v_raw_sar IS NOT NULL THEN
                RAISE WARNING
                    'claim_early_adopter_seat: payment % has unreadable offer_sar % — '
                    'using batch % price %', p_payment_id, v_raw_sar, v_batch.bid, v_batch.bprice;
            END IF;
            v_price := v_batch.bprice;
        END IF;

        -- regex and cast in separate statements: SQL does not promise to
        -- evaluate the left side of an AND first
        v_months := NULL;
        IF v_raw_mon ~ '^[0-9]{1,2}$' THEN
            v_months := v_raw_mon::integer;
            IF v_months < 1 OR v_months > 12 THEN
                v_months := NULL;
            END IF;
        END IF;
        IF v_months IS NULL THEN
            IF v_raw_mon IS NOT NULL THEN
                RAISE WARNING
                    'claim_early_adopter_seat: payment % has unreadable offer_months % — '
                    'using batch % months %', p_payment_id, v_raw_mon, v_batch.bid, v_batch.bmonths;
            END IF;
            v_months := v_batch.bmonths;
        END IF;

        -- THE INVARIANT, per quote: a batch seat holder is someone charged the
        -- quoted price (or less). gross = amount + credit = the price that was
        -- on the screen; one cent covers q2 rounding; NULL fails closed (138).
        v_gross := v_pay.amount_sar + COALESCE(v_pay.upgrade_credit_sar, 0);
        IF v_gross IS NULL OR v_gross > v_price + 0.01 THEN
            RAISE NOTICE
                'claim_early_adopter_seat: payment % was quoted % (offer % in batch %) — no seat',
                p_payment_id, v_gross, v_price, v_batch.bid;
            RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'not_promo_priced'::text;
            RETURN;
        END IF;

        -- The user's live seat, if any (early_adopter_seats_one_live: ≤ 1).
        SELECT s.seat_id AS hid, s.batch_id AS hbatch, s.promo_ends_at AS hends,
               s.over_capacity AS hover
          INTO v_held
          FROM public.early_adopter_seats s
         WHERE s.user_id = p_user_id
           AND s.released_at IS NULL
         ORDER BY s.claimed_at DESC
         LIMIT 1;
        v_has_held := FOUND;

        IF v_has_held THEN
            IF v_held.hbatch IS NOT DISTINCT FROM v_batch.bid THEN
                -- already seated in this very batch (another payment of the
                -- same quote): keep the seat and its window
                RETURN QUERY SELECT v_held.hid, v_held.hends, v_held.hover, 'already_claimed'::text;
                RETURN;
            END IF;
        END IF;

        -- Capacity of THIS batch, under the lock, before the insert. Past the
        -- limit the seat is granted anyway and stamped (§1.4-5, 138 §3.5).
        SELECT count(*) INTO v_live
          FROM public.early_adopter_seats s
         WHERE s.released_at IS NULL
           AND s.batch_id = v_batch.bid;

        IF v_live >= v_batch.blimit THEN
            v_over := true;
            RAISE NOTICE
                'claim_early_adopter_seat: OVER CAPACITY — payment % was quoted batch % '
                'before it filled; granting seat % of %',
                p_payment_id, v_batch.bid, v_live + 1, v_batch.blimit;
        END IF;

        -- ANCHOR ON paid_at, NEVER now() (137/138: idempotent BY VALUE — both
        -- confirmation paths compute the same window).
        v_at   := COALESCE(v_pay.paid_at, now());
        v_ends := v_at + make_interval(days => 30 * v_months);           -- (V1)

        -- Release + insert in ONE subtransaction: a unique_violation (a manual
        -- INSERT that skipped the lock) rolls the release back too.
        BEGIN
            IF v_has_held THEN
                -- (I4) legacy seat, other plan, or a spent / other batch of
                -- this plan: superseded by this purchase. Counts as used,
                -- never forfeits. (V5) remembers WHICH payment superseded it,
                -- so refunding that payment gives this seat back.
                UPDATE public.early_adopter_seats s
                   SET released_at            = now(),
                       release_reason         = 'upgraded',
                       released_by_payment_id = p_payment_id
                 WHERE s.seat_id = v_held.hid;
            END IF;

            INSERT INTO public.early_adopter_seats AS s
                (user_id, payment_id, claimed_at, promo_ends_at, over_capacity,
                 batch_id, plan_id, price_tier, price_sar)
            VALUES (p_user_id, p_payment_id, v_at, v_ends, v_over,
                    v_batch.bid, v_batch.bplan, v_batch.btier, v_price)          -- (V1)
            RETURNING s.seat_id, s.promo_ends_at, s.over_capacity
                 INTO v_id, v_ends, v_over;
        EXCEPTION WHEN unique_violation THEN
            SELECT s.seat_id AS id, s.promo_ends_at AS ends, s.over_capacity AS over_cap
              INTO v_seat
              FROM public.early_adopter_seats s
             WHERE s.payment_id = p_payment_id
                OR (s.user_id = p_user_id AND s.released_at IS NULL)
             ORDER BY s.claimed_at DESC
             LIMIT 1;

            RETURN QUERY SELECT v_seat.id, v_seat.ends, v_seat.over_cap, 'already_claimed'::text;
            RETURN;
        END;

        RETURN QUERY SELECT v_id, v_ends, v_over, 'claimed'::text;
        RETURN;
    END IF;

    -- ══ legacy path — 183's body from here ═════════════════════════════════
    -- Idempotency key 2: the user already holds a live seat (an upgrade
    -- carries the window over; 138 §1 rule 8).
    SELECT s.seat_id AS id, s.promo_ends_at AS ends, s.over_capacity AS over_cap
      INTO v_seat
      FROM public.early_adopter_seats s
     WHERE s.user_id = p_user_id
       AND s.released_at IS NULL;

    IF FOUND THEN
        RETURN QUERY SELECT v_seat.id, v_seat.ends, v_seat.over_cap, 'already_claimed'::text;
        RETURN;
    END IF;

    SELECT p.promo_price_sar AS promo, p.billing_cycle AS cycle
      INTO v_plan
      FROM public.plans p
     WHERE p.plan_id = v_pay.plan_id;

    IF NOT FOUND
       OR v_plan.promo IS NULL
       OR v_plan.cycle IS DISTINCT FROM 'recurring_30d' THEN
        RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'plan_not_eligible'::text;
        RETURN;
    END IF;

    SELECT c.ladder_v2, c.ladder_v2_at
      INTO v_v2, v_v2_at
      FROM public.early_adopter_campaign c
     WHERE c.id;

    -- FORFEITURE — the same predicate effective_plan_price (a) uses, and like
    -- it switched off while ladder_v2 is on (192). 'upgraded' never matches.
    IF NOT COALESCE(v_v2, false)
       AND EXISTS (SELECT 1
                     FROM public.early_adopter_seats s
                    WHERE s.user_id = p_user_id
                      AND s.release_reason = 'cancelled')
       AND NOT public.is_intro_offer_member(p_user_id) THEN
        RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'forfeited'::text;
        RETURN;
    END IF;

    -- THE PROMO-QUOTE GATE (138): charged the legacy promo price or less.
    v_gross := v_pay.amount_sar + COALESCE(v_pay.upgrade_credit_sar, 0);

    IF v_gross IS NULL OR v_gross > v_plan.promo + 0.01 THEN
        RAISE NOTICE
            'claim_early_adopter_seat: payment % was quoted % (promo is %) — '
            'no seat. This is normal for a pre-campaign quote settling after the '
            'campaign opened.',
            p_payment_id, v_gross, v_plan.promo;
        RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'not_promo_priced'::text;
        RETURN;
    END IF;

    -- (R2) NO NEW LEGACY SEATS AFTER THE FLIP. While ladder_v2 is on, every
    -- promo checkout is stamped with a batch, so an UNSTAMPED payment created at
    -- or after the flip that is nonetheless priced at or below the legacy promo
    -- is a checkout bug (or the old backend): it must not mint a 90-day legacy
    -- seat. Checked after the gate on purpose — a list-priced sale has already
    -- answered 'not_promo_priced' above, exactly as today, so only the anomaly
    -- lands here, on the backend's ERROR branch. A payment created BEFORE the
    -- flip keeps today's claim: its quote was the legacy promo (the quote is the
    -- promise). With the flag back off, the legacy claim applies again.
    IF COALESCE(v_v2, false)
       AND v_v2_at IS NOT NULL
       AND v_pay.created_at >= v_v2_at THEN
        RAISE WARNING
            'claim_early_adopter_seat: payment % (plan %, gross %) was created after '
            'the ladder_v2 flip (%) with NO promo_batch_id yet at or below the legacy '
            'promo % — no seat. Checkout bug: every promo sale after the flip must be '
            'stamped with the batch promo_quote returned.',
            p_payment_id, v_pay.plan_id, v_gross, v_v2_at, v_plan.promo;
        RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'plan_not_eligible'::text;
        RETURN;
    END IF;

    SELECT c.seat_limit AS lim, c.promo_days AS days, c.enabled AS is_on
      INTO v_camp
      FROM public.early_adopter_campaign c
     WHERE c.id;

    IF NOT FOUND THEN
        RAISE WARNING
            'claim_early_adopter_seat: NO early_adopter_campaign ROW — payment % '
            'was charged the promo price and cannot be seated. Restore the row '
            '(migration 138 §3) and re-run the claim.',
            p_payment_id;
        RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'campaign_disabled'::text;
        RETURN;
    END IF;

    IF NOT v_camp.is_on THEN
        RAISE NOTICE
            'claim_early_adopter_seat: campaign switch is OFF but payment % was '
            'charged the promo price — seating it anyway (a quote outstanding at '
            'the flip). No new promo quotes can be issued while the flag is down.',
            p_payment_id;
    END IF;

    SELECT count(*) INTO v_live
      FROM public.early_adopter_seats s
     WHERE s.released_at IS NULL;

    IF v_live >= v_camp.lim THEN
        v_over := true;
        RAISE NOTICE
            'claim_early_adopter_seat: OVER CAPACITY — payment % (gross %) '
            'was quoted the promo price; granting seat % of %',
            p_payment_id, v_gross, v_live + 1, v_camp.lim;
    END IF;

    v_at   := COALESCE(v_pay.paid_at, now());
    v_ends := v_at + make_interval(days => v_camp.days);

    BEGIN
        INSERT INTO public.early_adopter_seats AS s
            (user_id, payment_id, claimed_at, promo_ends_at, over_capacity)
        VALUES (p_user_id, p_payment_id, v_at, v_ends, v_over)
        RETURNING s.seat_id, s.promo_ends_at, s.over_capacity
             INTO v_id, v_ends, v_over;
    EXCEPTION WHEN unique_violation THEN
        SELECT s.seat_id AS id, s.promo_ends_at AS ends, s.over_capacity AS over_cap
          INTO v_seat
          FROM public.early_adopter_seats s
         WHERE s.payment_id = p_payment_id
            OR (s.user_id = p_user_id AND s.released_at IS NULL)
         ORDER BY s.claimed_at DESC
         LIMIT 1;

        RETURN QUERY SELECT v_seat.id, v_seat.ends, v_seat.over_cap, 'already_claimed'::text;
        RETURN;
    END;

    RETURN QUERY SELECT v_id, v_ends, v_over, 'claimed'::text;
END;
$function$;

-- Drift check (113's rule, made exact): undo this file's two edits on the new
-- body and compare with the §0 snapshot of the body that was live before. Both
-- sides are whitespace-normalised, so CRLF vs LF and re-indentation do not
-- matter; any other difference is drift (or a non-verbatim copy above) and
-- aborts the run, which rolls the replace back. A re-run (live = this file's
-- body) passes through the second branch.
DO $$
DECLARE
    v_old  TEXT := current_setting('m194.claim_src_md5', true);
    v_new  TEXT;
    v_wall TEXT := btrim(regexp_replace($wall$
    -- 194: a payment that moved no real money (store sandbox / RevenueCat Test
    -- Store, livemode false) never takes a seat. After key 1 on purpose: a seat
    -- this payment already holds is still reported, never hidden.
    IF v_pay.livemode IS FALSE THEN
        RAISE NOTICE 'claim_early_adopter_seat: payment % is not live (livemode false) — no seat', p_payment_id;
        RETURN QUERY SELECT NULL::uuid, NULL::timestamptz, false, 'plan_not_eligible'::text;
        RETURN;
    END IF;$wall$, '\s+', ' ', 'g'));
    v_rev  TEXT;
BEGIN
    IF v_old IS NULL OR v_old = '' THEN
        RAISE EXCEPTION '194: the §0 snapshot of claim_early_adopter_seat is missing — run the file whole';
    END IF;
    SELECT btrim(regexp_replace(p.prosrc, '\s+', ' ', 'g')) INTO v_new
      FROM pg_proc p
     WHERE p.oid = to_regprocedure('public.claim_early_adopter_seat(uuid, uuid)');

    IF position(v_wall IN v_new) = 0
       OR position(', t.livemode' IN v_new) = 0 THEN
        RAISE EXCEPTION '194: the drift check''s copy of the livemode wall does not match the function body — fix the file';
    END IF;

    v_rev := replace(replace(v_new, ' ' || v_wall, ''), ', t.livemode', '');

    IF v_old NOT IN (md5(v_rev), md5(v_new)) THEN
        RAISE EXCEPTION
            '194: claim_early_adopter_seat on prod was not 192 §6.7''s body (or 194''s) before this '
            'replace — either prod drifted, or this file''s copy is not verbatim. Diff '
            'pg_get_functiondef(''public.claim_early_adopter_seat(uuid, uuid)''::regprocedure) '
            'against 192 §6.7 and reconcile. Nothing changed.';
    END IF;
END $$;

COMMENT ON FUNCTION public.claim_early_adopter_seat(uuid, uuid) IS
    'Seat a paid pro/max purchase (138; intro exemption 183; batches 192). Called '
    'AFTER grant_plan, under pg_advisory_xact_lock(hashtext(''early_adopter_seats'')). '
    'Idempotent on payment_id. V2 PATH — the payment carries promo_batch_id '
    '(honoured even if ladder_v2 was turned off since): plan must match the batch; '
    'the QUOTED terms (intro_offer_terms offer_sar / offer_months; the batch row '
    'only if absent) set the gate amount_sar + upgrade_credit_sar <= offer + 0.01, '
    'the seat price_sar and promo_ends_at = paid_at + 30 × offer_months days; any '
    'live seat of the user not in this batch is released ''upgraded'' with '
    'released_by_payment_id = this payment (a Pro → Max switch, a legacy seat, a '
    'spent window); the new seat copies batch_id/plan_id/price_tier; '
    'over_capacity when the batch already had seat_limit live seats. LEGACY PATH '
    '(no promo_batch_id): 183''s body — a live seat carries over, gate against '
    'plans.promo_price_sar, window promo_days — with the ''cancelled'' forfeiture '
    'skipped while ladder_v2 is on, and (R2) while ladder_v2 is on a payment '
    'created at or after early_adopter_campaign.ladder_v2_at that passes the '
    'legacy gate gets NO seat (plan_not_eligible + WARNING: an unstamped promo '
    'sale after the flip is a checkout bug); payments created before the flip '
    'keep the legacy claim. 194: a payment with livemode = false (store sandbox / '
    'Test Store) gets NO seat on either path (plan_not_eligible + NOTICE), checked '
    'right after the payment_id idempotency key so an existing seat is still '
    'reported. Actions unchanged: claimed / already_claimed '
    '/ not_promo_priced / campaign_disabled / forfeited / plan_not_eligible / '
    'payment_not_found / user_mismatch; seat_id IS NULL ⇔ no seat. Never raises '
    'on a missing payment. Service-role only.';

REVOKE EXECUTE ON FUNCTION public.claim_early_adopter_seat(uuid, uuid)
    FROM PUBLIC, anon, authenticated;
GRANT  EXECUTE ON FUNCTION public.claim_early_adopter_seat(uuid, uuid) TO service_role;


-- ════════════════════════════════════════════════════════════════════════════
-- 7. Verification — structure, seed, grants, signature. Any failure aborts.
-- ════════════════════════════════════════════════════════════════════════════
DO $$
DECLARE
    v_n     BIGINT;
    v_row   RECORD;
    v_t     TEXT;
    v_seq   TEXT;
    v_sig   CONSTANT TEXT := 'public.grant_store_plan(uuid, text, text, uuid, timestamptz)';
    v_def   BOOLEAN;
    v_cfg   TEXT[];
    v_vals  TEXT;
BEGIN
    -- ── 7.1 new columns: present, typed, nullability as the spec says ──────
    FOR v_row IN
        SELECT v.tbl, v.col, v.typ, v.want_nn,
               format_type(a.atttypid, a.atttypmod) AS got_typ,
               a.attnotnull                         AS got_nn
          FROM (VALUES
                ('payment_transactions', 'livemode',                      'boolean',                  true),
                ('payment_transactions', 'store_transaction_id',          'text',                     false),
                ('payment_transactions', 'store_original_transaction_id', 'text',                     false),
                ('payment_transactions', 'store_product_id',              'text',                     false),
                ('payment_transactions', 'store_offer_ref',               'text',                     false),
                ('payment_transactions', 'store_period_type',             'text',                     false),
                ('payment_transactions', 'store_currency',                'text',                     false),
                ('payment_transactions', 'store_price_local',             'numeric',                  false),
                ('user_subscriptions',   'store_product_id',              'text',                     false),
                ('user_subscriptions',   'store_original_transaction_id', 'text',                     false),
                ('user_subscriptions',   'store_billing_issue_at',        'timestamp with time zone', false)
               ) v(tbl, col, typ, want_nn)
          LEFT JOIN pg_attribute a
            ON a.attrelid = to_regclass('public.' || v.tbl)::oid
           AND a.attname = v.col
           AND NOT a.attisdropped
    LOOP
        IF v_row.got_typ IS NULL THEN
            RAISE EXCEPTION '194: %.% is missing', v_row.tbl, v_row.col;
        END IF;
        IF v_row.got_typ <> v_row.typ OR v_row.got_nn <> v_row.want_nn THEN
            RAISE EXCEPTION '194: %.% is % (NOT NULL %), expected % (NOT NULL %)',
                v_row.tbl, v_row.col, v_row.got_typ, v_row.got_nn, v_row.typ, v_row.want_nn;
        END IF;
    END LOOP;

    IF (SELECT pg_get_expr(d.adbin, d.adrelid)
          FROM pg_attrdef d
          JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
         WHERE d.adrelid = 'public.payment_transactions'::regclass
           AND a.attname = 'livemode') IS DISTINCT FROM 'true' THEN
        RAISE EXCEPTION '194: payment_transactions.livemode must DEFAULT true (every pre-194 row is live)';
    END IF;

    -- ── 7.2 the idempotency key and the chain index ─────────────────────────
    IF NOT EXISTS (
        SELECT 1
          FROM pg_index i
          JOIN pg_class c ON c.oid = i.indexrelid
         WHERE i.indrelid = 'public.payment_transactions'::regclass
           AND c.relname = 'uniq_payment_store_txn'
           AND i.indisunique AND i.indisvalid
           AND pg_get_indexdef(i.indexrelid) LIKE '%(provider, store_transaction_id)%'
           AND pg_get_expr(i.indpred, i.indrelid) LIKE '%store_transaction_id IS NOT NULL%') THEN
        RAISE EXCEPTION '194: uniq_payment_store_txn is missing or not UNIQUE (provider, store_transaction_id) WHERE store_transaction_id IS NOT NULL';
    END IF;
    IF to_regclass('public.idx_payment_store_original_txn') IS NULL THEN
        RAISE EXCEPTION '194: idx_payment_store_original_txn missing';
    END IF;

    -- ── 7.3 the guarded CHECKs: present, or skipped for a reported reason ──
    IF NOT EXISTS (SELECT 1 FROM pg_constraint con
                    WHERE con.conrelid = 'public.payment_transactions'::regclass
                      AND con.conname = 'payment_transactions_provider_check') THEN
        SELECT count(*) INTO v_n FROM public.payment_transactions t
         WHERE t.provider IS NOT NULL
           AND t.provider NOT IN ('moyasar', 'apple', 'google', 'test_store');
        IF v_n = 0 THEN
            RAISE EXCEPTION '194: payment_transactions_provider_check missing although no row violates it';
        END IF;
        RAISE WARNING '194: provider CHECK skipped — % violating row(s) (see the WARNING above)', v_n;
    ELSIF NOT EXISTS (SELECT 1 FROM pg_constraint con
                       WHERE con.conrelid = 'public.payment_transactions'::regclass
                         AND con.conname = 'payment_transactions_provider_check'
                         AND pg_get_constraintdef(con.oid) LIKE '%test_store%') THEN
        RAISE EXCEPTION '194: payment_transactions_provider_check exists but does not admit test_store — '
                        'an older definition; read it live and reconcile';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint con
                    WHERE con.conrelid = 'public.payment_transactions'::regclass
                      AND con.conname = 'payment_transactions_store_txn_check') THEN
        SELECT count(*) INTO v_n FROM public.payment_transactions t
         WHERE COALESCE(t.provider IN ('apple', 'google', 'test_store'), false)
               <> (t.store_transaction_id IS NOT NULL);
        IF v_n = 0 THEN
            RAISE EXCEPTION '194: payment_transactions_store_txn_check missing although no row violates it';
        END IF;
        RAISE WARNING '194: store_txn CHECK skipped — % violating row(s)', v_n;
    END IF;

    -- (192 V7) authenticated holds column-level SELECT on the pre-194 columns
    -- only, so the store columns are invisible to clients. If table-level
    -- SELECT came back, they are not — say so, it is not this file's to fix.
    IF has_column_privilege('authenticated', 'public.payment_transactions', 'store_transaction_id', 'SELECT')
       OR has_column_privilege('authenticated', 'public.payment_transactions', 'livemode', 'SELECT') THEN
        RAISE WARNING '194: authenticated can read the new payment_transactions columns — '
                      '192 V7''s column-level posture is gone; check the table grants';
    END IF;

    -- ── 7.4 the three new tables: RLS on, no policies, service_role only ───
    FOREACH v_t IN ARRAY ARRAY['store_offer_batches', 'revenuecat_events', 'store_crossover_refunds'] LOOP
        IF to_regclass('public.' || v_t) IS NULL THEN
            RAISE EXCEPTION '194: public.% missing', v_t;
        END IF;
        IF NOT (SELECT c.relrowsecurity FROM pg_class c
                 WHERE c.oid = to_regclass('public.' || v_t)::oid) THEN
            RAISE EXCEPTION '194: RLS is OFF on public.%', v_t;
        END IF;
        SELECT count(*) INTO v_n FROM pg_policies p
         WHERE p.schemaname = 'public' AND p.tablename = v_t;
        IF v_n <> 0 THEN
            RAISE EXCEPTION '194: public.% has % RLS polic(ies); expected none (service_role only)', v_t, v_n;
        END IF;
        -- has_table_privilege, not information_schema (183's note: the latter
        -- can read empty under the migration role — a vacuous pass)
        IF has_table_privilege('anon', 'public.' || v_t, 'SELECT, INSERT, UPDATE, DELETE')
           OR has_table_privilege('authenticated', 'public.' || v_t, 'SELECT, INSERT, UPDATE, DELETE')
           OR has_any_column_privilege('anon', 'public.' || v_t, 'SELECT, INSERT, UPDATE')
           OR has_any_column_privilege('authenticated', 'public.' || v_t, 'SELECT, INSERT, UPDATE') THEN
            RAISE EXCEPTION '194: public.% is readable/writable by anon or authenticated', v_t;
        END IF;
        IF NOT has_table_privilege('service_role', 'public.' || v_t, 'SELECT')
           OR NOT has_table_privilege('service_role', 'public.' || v_t, 'INSERT')
           OR NOT has_table_privilege('service_role', 'public.' || v_t, 'UPDATE') THEN
            RAISE EXCEPTION '194: service_role cannot read/write public.%', v_t;
        END IF;
    END LOOP;

    v_seq := pg_get_serial_sequence('public.store_offer_batches', 'id');
    IF has_sequence_privilege('anon', v_seq, 'USAGE, SELECT, UPDATE')
       OR has_sequence_privilege('authenticated', v_seq, 'USAGE, SELECT, UPDATE') THEN
        RAISE EXCEPTION '194: anon/authenticated hold privileges on %', v_seq;
    END IF;

    -- ── 7.5 named constraints (a pre-existing table of the same name that
    --        lacks one would have skipped CREATE TABLE silently) ──────────────
    FOR v_row IN
        SELECT * FROM (VALUES
            ('store_offer_batches',     'store_offer_batches_batch_id_fkey'),
            ('store_offer_batches',     'store_offer_batches_store_check'),
            ('store_offer_batches',     'store_offer_batches_offer_kind_check'),
            ('store_offer_batches',     'store_offer_batches_store_kind_check'),
            ('store_offer_batches',     'store_offer_batches_intro_ref_check'),
            ('store_offer_batches',     'store_offer_batches_window_check'),
            ('revenuecat_events',       'revenuecat_events_user_id_fkey'),
            ('revenuecat_events',       'revenuecat_events_payment_id_fkey'),
            ('store_crossover_refunds', 'store_crossover_refunds_user_id_fkey'),
            ('store_crossover_refunds', 'store_crossover_refunds_store_payment_id_fkey'),
            ('store_crossover_refunds', 'store_crossover_refunds_web_payment_id_fkey'),
            ('store_crossover_refunds', 'store_crossover_refunds_store_payment_id_key'),
            ('store_crossover_refunds', 'store_crossover_refunds_amount_sar_check'),
            ('store_crossover_refunds', 'store_crossover_refunds_status_check')
        ) c(tbl, conname)
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_constraint con
                        WHERE con.conrelid = to_regclass('public.' || v_row.tbl)::oid
                          AND con.conname = v_row.conname) THEN
            RAISE EXCEPTION '194: constraint %.% missing', v_row.tbl, v_row.conname;
        END IF;
    END LOOP;

    -- account deletion must not be blocked by, nor cascade into, money records
    IF EXISTS (SELECT 1 FROM pg_constraint con
                WHERE con.conname IN ('revenuecat_events_user_id_fkey',
                                      'store_crossover_refunds_user_id_fkey')
                  AND con.connamespace = 'public'::regnamespace
                  AND con.confdeltype <> 'n') THEN
        RAISE EXCEPTION '194: a users FK on the new tables is not ON DELETE SET NULL';
    END IF;

    -- the two partial unique indexes of §1.3
    IF NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                    WHERE i.indrelid = 'public.store_offer_batches'::regclass
                      AND c.relname = 'uniq_store_offer_batches_live_offer'
                      AND i.indisunique
                      AND pg_get_indexdef(i.indexrelid) LIKE '%(store, product_id, offer_kind, offer_ref)%'
                      AND pg_get_expr(i.indpred, i.indrelid) LIKE '%valid_to IS NULL%')
       OR NOT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                       WHERE i.indrelid = 'public.store_offer_batches'::regclass
                         AND c.relname = 'uniq_store_offer_batches_live_intro'
                         AND i.indisunique
                         AND pg_get_indexdef(i.indexrelid) LIKE '%(store, product_id)%'
                         AND pg_get_expr(i.indpred, i.indrelid) LIKE '%intro%'
                         AND pg_get_expr(i.indpred, i.indrelid) LIKE '%valid_to IS NULL%') THEN
        RAISE EXCEPTION '194: store_offer_batches partial unique indexes missing or wrong';
    END IF;
    IF to_regclass('public.idx_store_offer_batches_batch') IS NULL
       OR to_regclass('public.idx_revenuecat_events_user') IS NULL
       OR to_regclass('public.idx_revenuecat_events_payment') IS NULL
       OR to_regclass('public.idx_revenuecat_events_unprocessed') IS NULL
       OR to_regclass('public.idx_store_crossover_refunds_user') IS NULL
       OR to_regclass('public.idx_store_crossover_refunds_web_payment') IS NULL
       OR to_regclass('public.idx_store_crossover_refunds_pending') IS NULL THEN
        RAISE EXCEPTION '194: an index on the new tables is missing';
    END IF;

    -- ── 7.6 seed rows = §1.3 (each mapping held, live or rolled over; each
    --        batch of the right plan) ────────────────────────────────────────
    FOR v_row IN
        SELECT v.*, b.plan_id AS batch_plan,
               (SELECT count(*) FROM public.store_offer_batches o
                 WHERE (o.store, o.product_id, o.offer_kind, o.offer_ref, o.batch_id)
                       = (v.store, v.product_id, v.offer_kind, v.offer_ref, v.batch_id)) AS n_any,
               (SELECT count(*) FROM public.store_offer_batches o
                 WHERE (o.store, o.product_id, o.offer_kind, o.offer_ref, o.batch_id)
                       = (v.store, v.product_id, v.offer_kind, v.offer_ref, v.batch_id)
                   AND o.valid_to IS NULL) AS n_live
          FROM (VALUES
                ('apple',  'rayhan_pro_monthly',       'intro',           'intro',    'pro_t2_a', 'pro'),
                ('apple',  'rayhan_pro_monthly',       'promotional',     'pro_t2_a', 'pro_t2_a', 'pro'),
                ('apple',  'rayhan_pro_monthly_offer', 'intro',           'intro',    'pro_t1_a', 'pro'),
                ('apple',  'rayhan_pro_monthly_offer', 'promotional',     'pro_t1_a', 'pro_t1_a', 'pro'),
                ('apple',  'rayhan_max_monthly',       'intro',           'intro',    'max_t1_a', 'max'),
                ('apple',  'rayhan_max_monthly',       'promotional',     'max_t1_a', 'max_t1_a', 'max'),
                ('apple',  'rayhan_max_monthly',       'promotional',     'max_t2_a', 'max_t2_a', 'max'),
                ('google', 'pro:monthly',              'developer_offer', 'pro-t1-a', 'pro_t1_a', 'pro'),
                ('google', 'pro:monthly',              'developer_offer', 'pro-t2-a', 'pro_t2_a', 'pro'),
                ('google', 'max:monthly',              'developer_offer', 'max-t1-a', 'max_t1_a', 'max'),
                ('google', 'max:monthly',              'developer_offer', 'max-t2-a', 'max_t2_a', 'max')
               ) v(store, product_id, offer_kind, offer_ref, batch_id, plan)
          LEFT JOIN public.promo_batches b ON b.batch_id = v.batch_id
    LOOP
        IF v_row.batch_plan IS DISTINCT FROM v_row.plan THEN
            RAISE EXCEPTION '194: seed batch % is plan %, expected % (product %)',
                v_row.batch_id, v_row.batch_plan, v_row.plan, v_row.product_id;
        END IF;
        IF v_row.n_any = 0 THEN
            RAISE EXCEPTION '194: seed mapping % / % / % / % → % is missing',
                v_row.store, v_row.product_id, v_row.offer_kind, v_row.offer_ref, v_row.batch_id;
        END IF;
        IF v_row.n_live = 0 THEN
            RAISE NOTICE '194: seed mapping % / % / % / % → % was rolled over since seeding — kept as is',
                v_row.store, v_row.product_id, v_row.offer_kind, v_row.offer_ref, v_row.batch_id;
        END IF;
    END LOOP;

    -- ── 7.7 grant_store_plan: one overload, grant_plan's RETURNS, definer,
    --        pinned search_path, service_role only ──────────────────────────
    SELECT count(*) INTO v_n
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND p.proname = 'grant_store_plan';
    IF v_n <> 1 THEN
        RAISE EXCEPTION '194: public.grant_store_plan has % overload(s), expected exactly 1', v_n;
    END IF;
    IF to_regprocedure(v_sig) IS NULL THEN
        RAISE EXCEPTION '194: grant_store_plan does not have the signature %', v_sig;
    END IF;
    IF pg_get_function_result(to_regprocedure(v_sig))
           IS DISTINCT FROM 'TABLE(plan_id text, name_ar text, expires_at timestamp with time zone)'
       OR pg_get_function_result(to_regprocedure(v_sig))
           IS DISTINCT FROM pg_get_function_result(to_regprocedure('public.grant_plan(uuid, text, text, uuid)')) THEN
        RAISE EXCEPTION '194: grant_store_plan returns %, grant_plan returns % — they must match',
            pg_get_function_result(to_regprocedure(v_sig)),
            pg_get_function_result(to_regprocedure('public.grant_plan(uuid, text, text, uuid)'));
    END IF;
    SELECT p.prosecdef, p.proconfig INTO v_def, v_cfg
      FROM pg_proc p WHERE p.oid = to_regprocedure(v_sig);
    IF NOT v_def THEN
        RAISE EXCEPTION '194: grant_store_plan is not SECURITY DEFINER';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM unnest(COALESCE(v_cfg, ARRAY[]::text[])) c(setting)
                    WHERE c.setting LIKE 'search_path=%public%') THEN
        RAISE EXCEPTION '194: grant_store_plan has no pinned search_path (proconfig = %)', v_cfg;
    END IF;
    IF has_function_privilege('anon', v_sig, 'EXECUTE')
       OR has_function_privilege('authenticated', v_sig, 'EXECUTE') THEN
        RAISE EXCEPTION '194: anon/authenticated can EXECUTE % — anyone could grant themselves Max', v_sig;
    END IF;
    IF NOT has_function_privilege('service_role', v_sig, 'EXECUTE') THEN
        RAISE EXCEPTION '194: service_role cannot EXECUTE %', v_sig;
    END IF;

    -- grant_plan is untouched and still unique (store Basic calls it by name)
    SELECT count(*) INTO v_n
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND p.proname = 'grant_plan';
    IF v_n <> 1 THEN
        RAISE EXCEPTION '194: public.grant_plan has % overload(s), expected exactly 1', v_n;
    END IF;

    -- ── 7.8 (A1) the receipt trigger calls the Moyasar-only body ───────────
    IF NOT EXISTS (SELECT 1 FROM pg_trigger tg
                    WHERE tg.tgrelid = 'public.payment_transactions'::regclass
                      AND tg.tgname = 'trg_payment_receipt_no'
                      AND NOT tg.tgisinternal
                      AND tg.tgenabled <> 'D'
                      AND tg.tgfoid = to_regprocedure('public.assign_payment_receipt_no()')::oid)
       OR NOT EXISTS (SELECT 1 FROM pg_proc p
                       WHERE p.oid = to_regprocedure('public.assign_payment_receipt_no()')
                         AND p.prosrc LIKE '%COALESCE(NEW.provider, ''moyasar'') = ''moyasar''%') THEN
        RAISE EXCEPTION '194: trg_payment_receipt_no is missing / disabled, or assign_payment_receipt_no '
                        'lacks the Moyasar-only condition';
    END IF;

    -- ── 7.9 (A2) the renewal guard: unique, valid, 132's terms + provider ──
    IF NOT EXISTS (
        SELECT 1
          FROM pg_index i
          JOIN pg_class c ON c.oid = i.indexrelid
         WHERE i.indrelid = 'public.payment_transactions'::regclass
           AND c.relname = 'uniq_payment_renewal_period'
           AND i.indisunique AND i.indisvalid
           AND pg_get_indexdef(i.indexrelid) LIKE '%(user_id, plan_id, period_start)%'
           AND pg_get_expr(i.indpred, i.indrelid) LIKE '%initiated_by = ''renewal''%'
           AND pg_get_expr(i.indpred, i.indrelid) LIKE '%status <> ''failed''%'
           AND pg_get_expr(i.indpred, i.indrelid) LIKE '%user_id IS NOT NULL%'
           AND pg_get_expr(i.indpred, i.indrelid) LIKE '%period_start IS NOT NULL%'
           AND pg_get_expr(i.indpred, i.indrelid) LIKE '%COALESCE(provider, ''moyasar''%) = ''moyasar''%') THEN
        RAISE EXCEPTION '194: uniq_payment_renewal_period is missing, invalid, or not scoped to Moyasar (%)',
            (SELECT pg_get_indexdef(to_regclass('public.uniq_payment_renewal_period')));
    END IF;
    IF to_regclass('public.uniq_payment_renewal_period_194') IS NOT NULL THEN
        RAISE EXCEPTION '194: the temp index uniq_payment_renewal_period_194 was left behind';
    END IF;

    -- ── 7.10 (A3) claim_early_adopter_seat: still ONE overload, 192's
    --        signature and RETURNS, definer, pinned path, service_role only,
    --        and the livemode wall in place ────────────────────────────────
    SELECT count(*) INTO v_n
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND p.proname = 'claim_early_adopter_seat';
    IF v_n <> 1 OR to_regprocedure('public.claim_early_adopter_seat(uuid, uuid)') IS NULL THEN
        RAISE EXCEPTION '194: claim_early_adopter_seat has % overload(s) / lost its signature — 192''s guard would go red', v_n;
    END IF;
    IF pg_get_function_result(to_regprocedure('public.claim_early_adopter_seat(uuid, uuid)'))
           IS DISTINCT FROM 'TABLE(seat_id uuid, promo_ends_at timestamp with time zone, over_capacity boolean, action text)' THEN
        RAISE EXCEPTION '194: claim_early_adopter_seat returns %',
            pg_get_function_result(to_regprocedure('public.claim_early_adopter_seat(uuid, uuid)'));
    END IF;
    SELECT p.prosecdef, p.proconfig INTO v_def, v_cfg
      FROM pg_proc p WHERE p.oid = to_regprocedure('public.claim_early_adopter_seat(uuid, uuid)');
    IF NOT v_def
       OR NOT EXISTS (SELECT 1 FROM unnest(COALESCE(v_cfg, ARRAY[]::text[])) c(setting)
                       WHERE c.setting LIKE 'search_path=%public%') THEN
        RAISE EXCEPTION '194: claim_early_adopter_seat lost SECURITY DEFINER or its pinned search_path';
    END IF;
    IF has_function_privilege('anon', 'public.claim_early_adopter_seat(uuid, uuid)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.claim_early_adopter_seat(uuid, uuid)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.claim_early_adopter_seat(uuid, uuid)', 'EXECUTE') THEN
        RAISE EXCEPTION '194: claim_early_adopter_seat EXECUTE grants are not service_role-only';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_proc p
                    WHERE p.oid = to_regprocedure('public.claim_early_adopter_seat(uuid, uuid)')
                      AND p.prosrc LIKE '%v_pay.livemode IS FALSE%') THEN
        RAISE EXCEPTION '194: claim_early_adopter_seat lacks the livemode wall';
    END IF;

    -- ── 7.11 (A4) users.purchases_user_id: uuid, NOT NULL, default
    --        gen_random_uuid(), UNIQUE on exactly that column, no NULLs ─────
    IF NOT EXISTS (SELECT 1 FROM pg_attribute a
                    WHERE a.attrelid = 'public.users'::regclass
                      AND a.attname = 'purchases_user_id'
                      AND NOT a.attisdropped
                      AND format_type(a.atttypid, a.atttypmod) = 'uuid'
                      AND a.attnotnull) THEN
        RAISE EXCEPTION '194: users.purchases_user_id is missing, not uuid, or nullable';
    END IF;
    IF (SELECT pg_get_expr(d.adbin, d.adrelid)
          FROM pg_attrdef d
          JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
         WHERE d.adrelid = 'public.users'::regclass
           AND a.attname = 'purchases_user_id') IS DISTINCT FROM 'gen_random_uuid()' THEN
        RAISE EXCEPTION '194: users.purchases_user_id must DEFAULT gen_random_uuid() (new signups get theirs from it)';
    END IF;
    -- the named UNIQUE, and it is unique on (purchases_user_id) alone
    IF NOT EXISTS (
        SELECT 1
          FROM pg_index i
          JOIN pg_class c ON c.oid = i.indexrelid
         WHERE i.indrelid = 'public.users'::regclass
           AND c.relname = 'users_purchases_user_id_key'
           AND i.indisunique AND i.indisvalid
           AND i.indpred IS NULL
           AND i.indnkeyatts = 1
           AND i.indkey[0] = (SELECT a.attnum FROM pg_attribute a
                               WHERE a.attrelid = 'public.users'::regclass
                                 AND a.attname = 'purchases_user_id')) THEN
        RAISE EXCEPTION '194: users_purchases_user_id_key is missing or not a plain UNIQUE on (purchases_user_id)';
    END IF;
    SELECT count(*) INTO v_n FROM public.users u WHERE u.purchases_user_id IS NULL;
    IF v_n <> 0 THEN
        RAISE EXCEPTION '194: % users row(s) have no purchases_user_id', v_n;
    END IF;
    -- (M1) opaque means unrelated: never equal to the id it replaces
    SELECT count(*) INTO v_n FROM public.users u WHERE u.purchases_user_id = u.user_id;
    IF v_n <> 0 THEN
        RAISE EXCEPTION '194: % users row(s) have purchases_user_id = user_id — not opaque', v_n;
    END IF;
    -- the grant posture A4 relies on (166): no client writes, anon no read
    IF has_table_privilege('anon', 'public.users', 'SELECT')
       OR has_column_privilege('anon', 'public.users', 'purchases_user_id', 'SELECT')
       OR has_column_privilege('authenticated', 'public.users', 'purchases_user_id', 'UPDATE')
       OR has_column_privilege('authenticated', 'public.users', 'purchases_user_id', 'INSERT') THEN
        RAISE EXCEPTION '194: a client role can read (anon) or write users.purchases_user_id — 166''s posture is gone';
    END IF;
    IF NOT (SELECT c.relrowsecurity FROM pg_class c WHERE c.oid = 'public.users'::regclass) THEN
        RAISE EXCEPTION '194: RLS is OFF on public.users — authenticated''s SELECT would expose every purchases_user_id';
    END IF;

    SELECT string_agg(format('%s=%s', COALESCE(x.provider, 'NULL'), x.n), ', ' ORDER BY x.provider)
      INTO v_vals
      FROM (SELECT t.provider, count(*) AS n
              FROM public.payment_transactions t GROUP BY t.provider) x;
    RAISE NOTICE '194: structure OK — ledger providers: %; live store mappings: %',
        COALESCE(v_vals, 'none'),
        (SELECT count(*) FROM public.store_offer_batches o WHERE o.valid_to IS NULL);
END $$;


-- ════════════════════════════════════════════════════════════════════════════
-- 8. Behavioural self-tests — a fake account, then ALL ROLLED BACK (§1.7).
-- ════════════════════════════════════════════════════════════════════════════
-- 192's pattern: everything runs inside an inner BEGIN … EXCEPTION block that
-- ends by raising a private SQLSTATE (LU194) and catching it. PostgreSQL rolls
-- the whole subtransaction back: the fake auth.users / users /
-- user_subscriptions rows, the payments, the mapping edits. Any real assertion
-- failure raises P0001, is NOT caught, and aborts the migration. Afterwards
-- the residue check proves nothing was left behind.
--
-- The fake account goes through auth.users so on_auth_user_created builds its
-- public.users + user_subscriptions rows exactly as a signup does (I12). Needs
-- the postgres role; checked.
--
--   [A] a store row INSERTed paid gets no receipt number (114 is UPDATE OF status)
--   [B] UNIQUE (provider, store_transaction_id) rejects a duplicate; the same
--       id under another store is a different sale
--   [C] the CHECKs: store_txn both ways, provider domain
--   [D] every refusal of grant_store_plan, each before any write
--   [E] first grant: store expiry (despite the trigger), fresh term, chain
--       stamped, issue / cancellation / code / dunning cleared, fulfilled once
--   [F] retries are no-ops (even with a different or stale expiry)
--   [G] renewal on the same chain keeps started_at and clears a billing issue
--   [H] a new chain on the same plan opens a fresh term
--   [I] Pro → Max on the same chain: plan change, store expiry still wins
--   [J] store_offer_batches: one live row per offer, rollover keeps history,
--       the store/kind pairing
--   [K] (A1) a store row UPDATEd into 'paid' gets no receipt number (store
--       half only — see the header's RECEIPT SEQUENCE note).
--   [L] (A2) two store renewals with the same (user, plan, period_start)
--       coexist; two Moyasar renewals do not (23505, uniq_payment_renewal_period)
--   [M] (A3) a non-live store payment carrying a promo_batch_id gets no seat;
--       the same sale live IS seated (the positive control); a seat that
--       exists is still reported after its payment turns non-live (key 1 first)
DO $selftest$
DECLARE
    -- residue snapshot
    v_pays0  BIGINT;
    v_users0 BIGINT;
    v_sob0   TEXT;
    v_rce0   BIGINT;
    v_scr0   BIGINT;
    v_seats0 BIGINT;
    v_sq0_last   BIGINT;
    v_sq0_called BOOLEAN;
    -- test state
    v_run    TEXT := replace(gen_random_uuid()::text, '-', '');
    v_auth   UUID := gen_random_uuid();
    v_uid    UUID;
    v_plan0  TEXT;
    v_c1     TEXT;
    v_c2     TEXT;
    v_c3     TEXT;
    v_p0     UUID;
    v_p1     UUID;
    v_p2     UUID;
    v_p3     UUID;
    v_p4     UUID;
    v_p5     UUID;
    v_p7     UUID;
    v_p8     UUID;
    v_rc_store   BIGINT;
    v_sq_last    BIGINT;
    v_sq_called  BOOLEAN;
    v_seat   UUID;
    v_terms  JSONB;
    -- deliberately NOT whole days: the assignment trigger would write
    -- now() + 30 days, so an exact match proves the store expiry won (I6)
    v_exp1   TIMESTAMPTZ := now() + interval '30 days 7 hours';
    v_exp2   TIMESTAMPTZ := now() + interval '60 days 7 hours';
    v_exp3   TIMESTAMPTZ := now() + interval '31 days 5 hours';
    v_exp4   TIMESTAMPTZ := now() + interval '45 days 3 hours';
    v_t0     TIMESTAMPTZ := now() - interval '10 days';
    v_pro_ar TEXT;
    v_max_ar TEXT;
    v_case   RECORD;
    v_r      RECORD;
    v_s      RECORD;
    v_o      RECORD;
    v_err    TEXT;
    v_con    TEXT;
    v_b      TEXT;
    v_b2     TEXT;
    v_n      BIGINT;
BEGIN
    SELECT count(*) INTO v_pays0  FROM public.payment_transactions;
    SELECT count(*) INTO v_users0 FROM public.users;
    SELECT md5(COALESCE(string_agg(o::text, '|' ORDER BY o.id), ''))
      INTO v_sob0 FROM public.store_offer_batches o;
    SELECT count(*) INTO v_rce0 FROM public.revenuecat_events;
    SELECT count(*) INTO v_scr0 FROM public.store_crossover_refunds;
    SELECT count(*) INTO v_seats0 FROM public.early_adopter_seats;
    -- [K]: the receipt series before the test (it must not move)
    SELECT q.last_value, q.is_called INTO v_sq0_last, v_sq0_called
      FROM public.payment_receipt_no_seq q;

    SELECT p.name_ar INTO v_pro_ar FROM public.plans p WHERE p.plan_id = 'pro';
    IF NOT FOUND THEN
        RAISE EXCEPTION '194 self-test: plans row ''pro'' missing';
    END IF;
    SELECT p.name_ar INTO v_max_ar FROM public.plans p WHERE p.plan_id = 'max';
    IF NOT FOUND THEN
        RAISE EXCEPTION '194 self-test: plans row ''max'' missing';
    END IF;

    IF NOT has_table_privilege('auth.users', 'INSERT') THEN
        RAISE EXCEPTION
            '194 self-test: this role cannot INSERT into auth.users (the fake account '
            'for the behavioural tests). Run the migration as postgres (SQL editor).';
    END IF;

    v_c1 := 'selftest-194-' || v_run || '-chain1';
    v_c2 := 'selftest-194-' || v_run || '-chain2';
    v_c3 := 'selftest-194-' || v_run || '-chain3';

    BEGIN
        -- ── setup: one fake account, built like a signup ──
        INSERT INTO auth.users (id, instance_id, aud, role, email,
                                raw_app_meta_data, raw_user_meta_data,
                                created_at, updated_at)
        VALUES (v_auth, '00000000-0000-0000-0000-000000000000', 'authenticated',
                'authenticated',
                format('selftest-194-%s@selftest.invalid', v_run),
                '{}'::jsonb, '{}'::jsonb, now(), now());

        SELECT u.user_id INTO v_uid FROM public.users u WHERE u.auth_id = v_auth;
        IF v_uid IS NULL THEN
            RAISE EXCEPTION '194 self-test: on_auth_user_created built no public.users row';
        END IF;
        -- (A4) a new signup gets its own opaque purchases id from the default
        IF NOT EXISTS (SELECT 1 FROM public.users u
                        WHERE u.user_id = v_uid
                          AND u.purchases_user_id IS NOT NULL
                          AND u.purchases_user_id <> u.user_id) THEN
            RAISE EXCEPTION '194 self-test [A4]: the signup row got no purchases_user_id (or got user_id)';
        END IF;

        -- dirty the row so [E] has something to clear (none of these name
        -- plan_id, so the assignment trigger stays out of it)
        UPDATE public.user_subscriptions s
           SET store_billing_issue_at = now() - interval '1 day',
               renewal_cancelled_at   = now() - interval '1 day',
               renewal_failed_count   = 2
         WHERE s.user_id = v_uid;
        GET DIAGNOSTICS v_n = ROW_COUNT;
        IF v_n <> 1 THEN
            RAISE EXCEPTION '194 self-test: the fake account has no user_subscriptions row (handle_new_user seed)';
        END IF;
        SELECT s.plan_id INTO v_plan0 FROM public.user_subscriptions s WHERE s.user_id = v_uid;

        -- ── payments: P0 unpaid, P1 the first store sale (Test Store) ──
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id,
             store_period_type, store_currency, store_price_local)
        VALUES (v_uid, 'pro', 94.90, 'failed', 'test_store', false,
                'selftest-194-' || v_run || '-t0', v_c1, 'rayhan_pro_monthly',
                'NORMAL', 'SAR', 94.90)
        RETURNING payment_id INTO v_p0;

        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, paid_at, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id,
             store_period_type, store_currency, store_price_local)
        VALUES (v_uid, 'pro', 94.90, 'paid', now(), 'test_store', false,
                'selftest-194-' || v_run || '-t1', v_c1, 'rayhan_pro_monthly',
                'NORMAL', 'SAR', 94.90)
        RETURNING payment_id INTO v_p1;

        -- [A]
        IF (SELECT t.receipt_no FROM public.payment_transactions t WHERE t.payment_id = v_p1) IS NOT NULL THEN
            RAISE EXCEPTION '194 self-test [A]: a store row inserted as paid was given a receipt_no — '
                            'trg_payment_receipt_no now fires on INSERT; store rows must be excluded';
        END IF;

        -- [B] the idempotency key
        v_con := NULL;
        BEGIN
            INSERT INTO public.payment_transactions
                (user_id, plan_id, amount_sar, status, paid_at, provider, livemode,
                 store_transaction_id, store_original_transaction_id, store_product_id)
            VALUES (v_uid, 'pro', 94.90, 'paid', now(), 'test_store', false,
                    'selftest-194-' || v_run || '-t1', v_c1, 'rayhan_pro_monthly');
        EXCEPTION WHEN unique_violation THEN
            GET STACKED DIAGNOSTICS v_con = CONSTRAINT_NAME;
        END;
        IF v_con IS DISTINCT FROM 'uniq_payment_store_txn' THEN
            RAISE EXCEPTION '194 self-test [B]: a duplicate (provider, store_transaction_id) was not '
                            'rejected by uniq_payment_store_txn (got %)', COALESCE(v_con, 'no error');
        END IF;
        -- per provider: the same id from another store is another sale
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, paid_at, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id)
        VALUES (v_uid, 'pro', 94.90, 'paid', now(), 'apple', false,
                'selftest-194-' || v_run || '-t1', v_c1, 'rayhan_pro_monthly');

        -- [C] the CHECKs (each only if it landed — §7 already judged a skip)
        IF EXISTS (SELECT 1 FROM pg_constraint con
                    WHERE con.conrelid = 'public.payment_transactions'::regclass
                      AND con.conname = 'payment_transactions_store_txn_check') THEN
            -- a Moyasar row never carries a store transaction id
            v_con := NULL;
            BEGIN
                INSERT INTO public.payment_transactions
                    (user_id, plan_id, amount_sar, status, provider, store_transaction_id)
                VALUES (v_uid, 'pro', 94.90, 'failed', 'moyasar', 'selftest-194-' || v_run || '-m');
            EXCEPTION WHEN check_violation THEN
                GET STACKED DIAGNOSTICS v_con = CONSTRAINT_NAME;
            END;
            IF v_con IS DISTINCT FROM 'payment_transactions_store_txn_check' THEN
                RAISE EXCEPTION '194 self-test [C moyasar + store id]: got %', COALESCE(v_con, 'no error');
            END IF;
            -- a store row always does (else it escapes the UNIQUE)
            v_con := NULL;
            BEGIN
                INSERT INTO public.payment_transactions
                    (user_id, plan_id, amount_sar, status, provider, livemode)
                VALUES (v_uid, 'pro', 94.90, 'failed', 'test_store', false);
            EXCEPTION WHEN check_violation THEN
                GET STACKED DIAGNOSTICS v_con = CONSTRAINT_NAME;
            END;
            IF v_con IS DISTINCT FROM 'payment_transactions_store_txn_check' THEN
                RAISE EXCEPTION '194 self-test [C store row without id]: got %', COALESCE(v_con, 'no error');
            END IF;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_constraint con
                    WHERE con.conrelid = 'public.payment_transactions'::regclass
                      AND con.conname = 'payment_transactions_provider_check') THEN
            v_con := NULL;
            BEGIN
                INSERT INTO public.payment_transactions
                    (user_id, plan_id, amount_sar, status, provider)
                VALUES (v_uid, 'pro', 94.90, 'failed', 'stripe');
            EXCEPTION WHEN check_violation THEN
                GET STACKED DIAGNOSTICS v_con = CONSTRAINT_NAME;
            END;
            IF v_con IS DISTINCT FROM 'payment_transactions_provider_check' THEN
                RAISE EXCEPTION '194 self-test [C provider domain]: got %', COALESCE(v_con, 'no error');
            END IF;
        END IF;

        -- [D] every refusal (each raises before any write; the inner block
        -- rolls back whatever it locked)
        FOR v_case IN
            SELECT * FROM (VALUES
                ('source is not a store', v_uid,             'pro',              'payment'::text, v_p1,              v_exp1,                    'store_source_invalid'),
                ('source NULL',           v_uid,             'pro',              NULL::text,      v_p1,              v_exp1,                    'store_source_invalid'),
                ('unknown plan',          v_uid,             'no_such_plan_194', 'test_store',    v_p1,              v_exp1,                    'plan_unknown'),
                ('payment NULL',          v_uid,             'pro',              'test_store',    NULL::uuid,        v_exp1,                    'payment_not_found'),
                ('unknown payment',       v_uid,             'pro',              'test_store',    gen_random_uuid(), v_exp1,                    'payment_not_found'),
                ('another user',          gen_random_uuid(), 'pro',              'test_store',    v_p1,              v_exp1,                    'payment_mismatch'),
                ('another plan',          v_uid,             'max',              'test_store',    v_p1,              v_exp1,                    'payment_mismatch'),
                ('another store',         v_uid,             'pro',              'apple',         v_p1,              v_exp1,                    'payment_mismatch'),
                ('not paid',              v_uid,             'pro',              'test_store',    v_p0,              v_exp1,                    'payment_not_paid'),
                ('expiry NULL',           v_uid,             'pro',              'test_store',    v_p1,              NULL::timestamptz,         'store_expiry_invalid'),
                ('expiry stale',          v_uid,             'pro',              'test_store',    v_p1,              now() - interval '2 days', 'store_expiry_invalid'),
                ('expiry infinite',       v_uid,             'pro',              'test_store',    v_p1,              'infinity'::timestamptz,   'store_expiry_invalid')
            ) c(label, uid, plan, src, pay, exp, want)
        LOOP
            v_err := NULL;
            BEGIN
                PERFORM * FROM public.grant_store_plan(v_case.uid, v_case.plan, v_case.src,
                                                       v_case.pay, v_case.exp);
            EXCEPTION WHEN raise_exception THEN
                v_err := SQLERRM;
            END;
            IF v_err IS DISTINCT FROM v_case.want THEN
                RAISE EXCEPTION '194 self-test [D %]: expected %, got %',
                    v_case.label, v_case.want, COALESCE(v_err, 'no error');
            END IF;
        END LOOP;
        IF (SELECT t.fulfilled_at FROM public.payment_transactions t WHERE t.payment_id = v_p1) IS NOT NULL
           OR (SELECT s.plan_id FROM public.user_subscriptions s WHERE s.user_id = v_uid)
              IS DISTINCT FROM v_plan0 THEN
            RAISE EXCEPTION '194 self-test [D]: a refused call wrote something';
        END IF;

        -- [E] the first grant (plan change → the trigger fires inside the upsert)
        SELECT * INTO v_r FROM public.grant_store_plan(v_uid, 'pro', 'test_store', v_p1, v_exp1);
        IF NOT FOUND
           OR (v_r.plan_id, v_r.name_ar, v_r.expires_at)
              IS DISTINCT FROM ('pro'::text, v_pro_ar, v_exp1) THEN
            RAISE EXCEPTION '194 self-test [E]: grant_store_plan returned %', v_r;
        END IF;
        SELECT s.plan_id, s.source, s.started_at, s.expires_at, s.redeemed_code,
               s.store_product_id, s.store_original_transaction_id,
               s.store_billing_issue_at, s.renewal_cancelled_at, s.renewal_failed_count
          INTO v_s
          FROM public.user_subscriptions s
         WHERE s.user_id = v_uid;
        IF (v_s.plan_id, v_s.source, v_s.started_at, v_s.expires_at, v_s.redeemed_code,
            v_s.store_product_id, v_s.store_original_transaction_id,
            v_s.store_billing_issue_at, v_s.renewal_cancelled_at, v_s.renewal_failed_count)
           IS DISTINCT FROM
           ('pro'::text, 'test_store'::text, now(), v_exp1, NULL::text,
            'rayhan_pro_monthly'::text, v_c1,
            NULL::timestamptz, NULL::timestamptz, 0) THEN
            RAISE EXCEPTION '194 self-test [E]: subscription after the first grant = % '
                            '(expires_at must be the store''s %, not now() + 30 days)', v_s, v_exp1;
        END IF;
        IF (SELECT t.fulfilled_at FROM public.payment_transactions t WHERE t.payment_id = v_p1)
           IS DISTINCT FROM now() THEN
            RAISE EXCEPTION '194 self-test [E]: P1 not marked fulfilled';
        END IF;

        -- [F] retries are no-ops. A BILLING_ISSUE lands in between (written
        -- alone, as the backend will): a retry must not clear it.
        UPDATE public.user_subscriptions s SET store_billing_issue_at = now() WHERE s.user_id = v_uid;
        SELECT * INTO v_r FROM public.grant_store_plan(v_uid, 'pro', 'test_store', v_p1,
                                                       v_exp1 + interval '99 days');
        IF v_r.expires_at IS DISTINCT FROM v_exp1 THEN
            RAISE EXCEPTION '194 self-test [F]: a retry moved the expiry (returned %)', v_r;
        END IF;
        -- (I4) a stale expiry on an already-fulfilled payment still answers
        SELECT * INTO v_r FROM public.grant_store_plan(v_uid, 'pro', 'test_store', v_p1, NULL);
        IF v_r.expires_at IS DISTINCT FROM v_exp1 THEN
            RAISE EXCEPTION '194 self-test [F]: a retry without an expiry returned %', v_r;
        END IF;
        SELECT s.expires_at, s.store_billing_issue_at INTO v_s
          FROM public.user_subscriptions s WHERE s.user_id = v_uid;
        IF v_s.expires_at IS DISTINCT FROM v_exp1 OR v_s.store_billing_issue_at IS NULL THEN
            RAISE EXCEPTION '194 self-test [F]: a retry wrote the subscription (%)', v_s;
        END IF;
        SELECT count(*) INTO v_n FROM public.payment_transactions t
         WHERE t.user_id = v_uid AND t.fulfilled_at IS NOT NULL;
        IF v_n <> 1 THEN
            RAISE EXCEPTION '194 self-test [F]: % fulfilled payments after the retries, expected 1', v_n;
        END IF;

        -- [G] renewal on the same chain: the term continues (started_at kept),
        -- the store's new expiry lands, the billing issue clears
        UPDATE public.user_subscriptions s SET started_at = v_t0 WHERE s.user_id = v_uid;
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, paid_at, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id,
             store_period_type, store_currency, store_price_local,
             initiated_by, period_start)
        VALUES (v_uid, 'pro', 94.90, 'paid', now(), 'test_store', false,
                'selftest-194-' || v_run || '-t2', v_c1, 'rayhan_pro_monthly',
                'NORMAL', 'SAR', 94.90,
                'renewal', now())
        RETURNING payment_id INTO v_p2;
        SELECT * INTO v_r FROM public.grant_store_plan(v_uid, 'pro', 'test_store', v_p2, v_exp2);
        SELECT s.started_at, s.expires_at, s.store_original_transaction_id, s.store_billing_issue_at
          INTO v_s FROM public.user_subscriptions s WHERE s.user_id = v_uid;
        IF (v_s.started_at, v_s.expires_at, v_s.store_original_transaction_id)
              IS DISTINCT FROM (v_t0, v_exp2, v_c1)
           OR v_s.store_billing_issue_at IS NOT NULL
           OR v_r.expires_at IS DISTINCT FROM v_exp2 THEN
            RAISE EXCEPTION '194 self-test [G renewal, same chain]: subscription = %, returned %', v_s, v_r;
        END IF;

        -- [H] a NEW chain on the same plan (a fresh purchase after a lapse, an
        -- intro on the offer product): fresh term
        UPDATE public.user_subscriptions s SET started_at = v_t0 WHERE s.user_id = v_uid;
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, paid_at, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id,
             store_offer_ref, store_period_type, store_currency, store_price_local)
        VALUES (v_uid, 'pro', 19.90, 'paid', now(), 'test_store', false,
                'selftest-194-' || v_run || '-t3', v_c2, 'rayhan_pro_monthly_offer',
                'intro', 'INTRO', 'SAR', 19.90)
        RETURNING payment_id INTO v_p3;
        SELECT * INTO v_r FROM public.grant_store_plan(v_uid, 'pro', 'test_store', v_p3, v_exp3);
        SELECT s.started_at, s.expires_at, s.store_original_transaction_id, s.store_product_id
          INTO v_s FROM public.user_subscriptions s WHERE s.user_id = v_uid;
        IF (v_s.started_at, v_s.expires_at, v_s.store_original_transaction_id, v_s.store_product_id)
           IS DISTINCT FROM (now(), v_exp3, v_c2, 'rayhan_pro_monthly_offer'::text) THEN
            RAISE EXCEPTION '194 self-test [H new chain, same plan]: subscription = %', v_s;
        END IF;

        -- [I] Pro → Max on the SAME chain (an Apple upgrade keeps the original
        -- transaction id): a plan change → fresh term, and the trigger's
        -- now() + 30 days must lose to the store's expiry again
        UPDATE public.user_subscriptions s SET started_at = v_t0 WHERE s.user_id = v_uid;
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, paid_at, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id,
             store_period_type, store_currency, store_price_local)
        VALUES (v_uid, 'max', 289.90, 'paid', now(), 'test_store', false,
                'selftest-194-' || v_run || '-t4', v_c2, 'rayhan_max_monthly',
                'NORMAL', 'SAR', 289.90)
        RETURNING payment_id INTO v_p4;
        SELECT * INTO v_r FROM public.grant_store_plan(v_uid, 'max', 'test_store', v_p4, v_exp4);
        SELECT s.plan_id, s.started_at, s.expires_at, s.store_product_id
          INTO v_s FROM public.user_subscriptions s WHERE s.user_id = v_uid;
        IF (v_s.plan_id, v_s.started_at, v_s.expires_at, v_s.store_product_id)
              IS DISTINCT FROM ('max'::text, now(), v_exp4, 'rayhan_max_monthly'::text)
           OR (v_r.plan_id, v_r.name_ar, v_r.expires_at)
              IS DISTINCT FROM ('max'::text, v_max_ar, v_exp4) THEN
            RAISE EXCEPTION '194 self-test [I Pro → Max]: subscription = %, returned %', v_s, v_r;
        END IF;

        SELECT count(*) INTO v_n FROM public.payment_transactions t
         WHERE t.user_id = v_uid AND t.fulfilled_at IS NOT NULL;
        IF v_n <> 4 THEN
            RAISE EXCEPTION '194 self-test: % fulfilled store payments, expected 4 (P1–P4)', v_n;
        END IF;

        -- [J1] one live row per store offer
        SELECT o.* INTO v_o FROM public.store_offer_batches o
         WHERE o.valid_to IS NULL ORDER BY o.id LIMIT 1;
        IF FOUND THEN
            v_con := NULL;
            BEGIN
                INSERT INTO public.store_offer_batches (store, product_id, offer_kind, offer_ref, batch_id)
                VALUES (v_o.store, v_o.product_id, v_o.offer_kind, v_o.offer_ref, v_o.batch_id);
            EXCEPTION WHEN unique_violation THEN
                GET STACKED DIAGNOSTICS v_con = CONSTRAINT_NAME;
            END;
            IF v_con IS NULL
               OR v_con NOT IN ('uniq_store_offer_batches_live_offer', 'uniq_store_offer_batches_live_intro') THEN
                RAISE EXCEPTION '194 self-test [J1]: a second live row for % / % / % / % was accepted (got %)',
                    v_o.store, v_o.product_id, v_o.offer_kind, v_o.offer_ref, COALESCE(v_con, 'no error');
            END IF;
        ELSE
            RAISE NOTICE '194 self-test [J1]: no live mapping to duplicate — skipped';
        END IF;

        -- [J2] a rollover keeps history: a purchase maps by the window that
        -- contained purchased_at (half-open), so a late webhook still finds the
        -- batch that was on sale
        SELECT o.* INTO v_o FROM public.store_offer_batches o
         WHERE o.store = 'apple' AND o.product_id = 'rayhan_max_monthly'
           AND o.offer_kind = 'intro' AND o.valid_to IS NULL;
        IF FOUND THEN
            SELECT b.batch_id INTO v_b FROM public.promo_batches b
             WHERE b.batch_id <> v_o.batch_id ORDER BY b.batch_id LIMIT 1;
            UPDATE public.store_offer_batches o
               SET valid_from = now() - interval '2 days',
                   valid_to   = now() - interval '1 day'
             WHERE o.id = v_o.id;
            INSERT INTO public.store_offer_batches (store, product_id, offer_kind, offer_ref, batch_id, valid_from)
            VALUES ('apple', 'rayhan_max_monthly', 'intro', 'intro', v_b, now() - interval '1 day');
            FOR v_case IN
                SELECT * FROM (VALUES
                    (now() - interval '36 hours', v_o.batch_id),
                    (now() - interval '1 day',    v_b),
                    (now(),                       v_b)
                ) x(ts, want)
            LOOP
                SELECT count(*), min(o.batch_id) INTO v_n, v_b2
                  FROM public.store_offer_batches o
                 WHERE o.store = 'apple' AND o.product_id = 'rayhan_max_monthly'
                   AND o.offer_kind = 'intro' AND o.offer_ref = 'intro'
                   AND o.valid_from <= v_case.ts
                   AND (o.valid_to IS NULL OR v_case.ts < o.valid_to);
                IF v_n <> 1 OR v_b2 IS DISTINCT FROM v_case.want THEN
                    RAISE EXCEPTION '194 self-test [J2]: at % the mapping gave % row(s) / %, expected %',
                        v_case.ts, v_n, v_b2, v_case.want;
                END IF;
            END LOOP;
        ELSE
            RAISE NOTICE '194 self-test [J2]: no live Apple max intro mapping — rollover test skipped';
        END IF;

        -- [J3] the store / kind pairing and the intro ref
        v_con := NULL;
        BEGIN
            INSERT INTO public.store_offer_batches (store, product_id, offer_kind, offer_ref, batch_id)
            VALUES ('google', 'pro:monthly', 'intro', 'intro', 'pro_t1_a');
        EXCEPTION WHEN check_violation THEN
            GET STACKED DIAGNOSTICS v_con = CONSTRAINT_NAME;
        END;
        IF v_con IS DISTINCT FROM 'store_offer_batches_store_kind_check' THEN
            RAISE EXCEPTION '194 self-test [J3 google intro]: got %', COALESCE(v_con, 'no error');
        END IF;
        v_con := NULL;
        BEGIN
            INSERT INTO public.store_offer_batches (store, product_id, offer_kind, offer_ref, batch_id)
            VALUES ('apple', 'selftest_194_product', 'intro', 'pro_t1_a', 'pro_t1_a');
        EXCEPTION WHEN check_violation THEN
            GET STACKED DIAGNOSTICS v_con = CONSTRAINT_NAME;
        END;
        IF v_con IS DISTINCT FROM 'store_offer_batches_intro_ref_check' THEN
            RAISE EXCEPTION '194 self-test [J3 intro ref]: got %', COALESCE(v_con, 'no error');
        END IF;

        -- [K] (A1) the paid TRANSITION (UPDATE OF status — the trigger's only
        -- event): a store row gets no receipt number. No Moyasar row is moved
        -- into paid here: that would draw a real, non-transactional number.
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id)
        VALUES (v_uid, 'pro', 94.90, 'initiated', 'test_store', false,
                'selftest-194-' || v_run || '-k1', v_c3, 'rayhan_pro_monthly')
        RETURNING payment_id INTO v_p5;

        UPDATE public.payment_transactions t
           SET status = 'paid', paid_at = now()
         WHERE t.payment_id = v_p5;
        SELECT t.receipt_no INTO v_rc_store FROM public.payment_transactions t WHERE t.payment_id = v_p5;

        IF v_rc_store IS NOT NULL THEN
            RAISE EXCEPTION '194 self-test [K]: a store row moved into paid took receipt_no % — '
                            'assign_payment_receipt_no still numbers store rows', v_rc_store;
        END IF;

        -- [L] (A2) store renewals sit outside the Moyasar double-charge guard
        -- (with 132's predicate the second row below would 23505)...
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, paid_at, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id,
             initiated_by, period_start)
        VALUES (v_uid, 'pro', 94.90, 'paid', now(), 'test_store', false,
                'selftest-194-' || v_run || '-l1', v_c3, 'rayhan_pro_monthly',
                'renewal', now() - interval '5 days'),
               (v_uid, 'pro', 94.90, 'paid', now(), 'test_store', false,
                'selftest-194-' || v_run || '-l2', v_c3, 'rayhan_pro_monthly',
                'renewal', now() - interval '5 days');
        -- ...and Moyasar renewals are still guarded
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, provider, initiated_by, period_start)
        VALUES (v_uid, 'pro', 94.90, 'initiated', 'moyasar', 'renewal', now() - interval '3 days');
        v_con := NULL;
        BEGIN
            INSERT INTO public.payment_transactions
                (user_id, plan_id, amount_sar, status, provider, initiated_by, period_start)
            VALUES (v_uid, 'pro', 94.90, 'initiated', 'moyasar', 'renewal', now() - interval '3 days');
        EXCEPTION WHEN unique_violation THEN
            GET STACKED DIAGNOSTICS v_con = CONSTRAINT_NAME;
        END;
        IF v_con IS DISTINCT FROM 'uniq_payment_renewal_period' THEN
            RAISE EXCEPTION '194 self-test [L]: a second Moyasar renewal for the same period was not '
                            'rejected by uniq_payment_renewal_period (got %)', COALESCE(v_con, 'no error');
        END IF;

        -- [M] (A3) the livemode wall in claim_early_adopter_seat. A Pro tier-2
        -- batch sale exactly as the store webhook will stamp it (spec §2.2-2).
        v_terms := jsonb_build_object('offer_sar', '59.90', 'offer_months', 2, 'store', true);
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, paid_at, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id,
             store_offer_ref, store_period_type, promo_batch_id, intro_offer_terms)
        VALUES (v_uid, 'pro', 59.90, 'paid', now(), 'test_store', false,
                'selftest-194-' || v_run || '-m1', v_c3, 'rayhan_pro_monthly',
                'intro', 'INTRO', 'pro_t2_a', v_terms)
        RETURNING payment_id INTO v_p7;
        SELECT * INTO v_r FROM public.claim_early_adopter_seat(v_uid, v_p7);
        IF NOT FOUND
           OR v_r.seat_id IS NOT NULL
           OR v_r.action IS DISTINCT FROM 'plan_not_eligible'
           OR EXISTS (SELECT 1 FROM public.early_adopter_seats s WHERE s.user_id = v_uid) THEN
            RAISE EXCEPTION '194 self-test [M non-live]: claim_early_adopter_seat returned % and/or seated the user', v_r;
        END IF;

        -- positive control: the same sale, LIVE, is seated — so the refusal
        -- above was the wall, not the batch, the price or the user
        INSERT INTO public.payment_transactions
            (user_id, plan_id, amount_sar, status, paid_at, provider, livemode,
             store_transaction_id, store_original_transaction_id, store_product_id,
             store_offer_ref, store_period_type, promo_batch_id, intro_offer_terms)
        VALUES (v_uid, 'pro', 59.90, 'paid', now(), 'apple', true,
                'selftest-194-' || v_run || '-m2', v_c3, 'rayhan_pro_monthly',
                'intro', 'INTRO', 'pro_t2_a', v_terms)
        RETURNING payment_id INTO v_p8;
        SELECT * INTO v_r FROM public.claim_early_adopter_seat(v_uid, v_p8);
        IF v_r.action IS DISTINCT FROM 'claimed' OR v_r.seat_id IS NULL THEN
            RAISE EXCEPTION '194 self-test [M live control]: claim_early_adopter_seat returned %', v_r;
        END IF;
        v_seat := v_r.seat_id;
        IF (SELECT s.batch_id FROM public.early_adopter_seats s WHERE s.seat_id = v_seat)
           IS DISTINCT FROM 'pro_t2_a' THEN
            RAISE EXCEPTION '194 self-test [M live control]: the seat is not in pro_t2_a';
        END IF;

        -- idempotency key 1 comes BEFORE the wall: a seat that exists is still
        -- reported after its payment turns non-live
        UPDATE public.payment_transactions t SET livemode = false WHERE t.payment_id = v_p8;
        SELECT * INTO v_r FROM public.claim_early_adopter_seat(v_uid, v_p8);
        IF v_r.action IS DISTINCT FROM 'already_claimed' OR v_r.seat_id IS DISTINCT FROM v_seat THEN
            RAISE EXCEPTION '194 self-test [M key 1 first]: claim_early_adopter_seat returned %', v_r;
        END IF;

        RAISE EXCEPTION USING ERRCODE = 'LU194', MESSAGE = '194 self-test sentinel — rolling back';
    EXCEPTION WHEN SQLSTATE 'LU194' THEN
        RAISE NOTICE '194: behavioural self-tests A–M passed; every test write rolled back';
    END;

    -- ── nothing left behind ──
    IF (SELECT count(*) FROM public.payment_transactions) <> v_pays0
       OR (SELECT count(*) FROM public.users) <> v_users0
       OR (SELECT count(*) FROM public.revenuecat_events) <> v_rce0
       OR (SELECT count(*) FROM public.store_crossover_refunds) <> v_scr0
       OR (SELECT count(*) FROM public.early_adopter_seats) <> v_seats0 THEN
        RAISE EXCEPTION '194 self-test left rows behind (payments/users/events/refunds/seats counts changed)';
    END IF;
    -- the receipt series did not move (no test may draw a receipt number)
    SELECT q.last_value, q.is_called INTO v_sq_last, v_sq_called
      FROM public.payment_receipt_no_seq q;
    IF (v_sq_last, v_sq_called) IS DISTINCT FROM (v_sq0_last, v_sq0_called) THEN
        RAISE EXCEPTION '194 self-test: payment_receipt_no_seq moved from (%, %) to (%, %) — '
                        'a self-test drew a receipt number', v_sq0_last, v_sq0_called, v_sq_last, v_sq_called;
    END IF;
    IF EXISTS (SELECT 1 FROM auth.users a WHERE a.email LIKE 'selftest-194-%') THEN
        RAISE EXCEPTION '194 self-test left fake auth.users rows behind';
    END IF;
    IF (SELECT md5(COALESCE(string_agg(o::text, '|' ORDER BY o.id), ''))
          FROM public.store_offer_batches o) IS DISTINCT FROM v_sob0 THEN
        RAISE EXCEPTION '194 self-test did not restore store_offer_batches';
    END IF;

    RAISE NOTICE '194: OK — inert: % store payment row(s), % store-sourced subscription(s)',
        (SELECT count(*) FROM public.payment_transactions t
          WHERE t.provider IN ('apple', 'google', 'test_store')),
        (SELECT count(*) FROM public.user_subscriptions s
          WHERE s.source IN ('apple', 'google', 'test_store'));
END $selftest$;

COMMIT;


-- ════════════════════════════════════════════════════════════════════════════
-- POST-APPLY CHECKS — run manually
-- ════════════════════════════════════════════════════════════════════════════
--
-- -- 1. The seed. EXPECT 11 live rows on the first apply.
-- SELECT store, product_id, offer_kind, offer_ref, batch_id, valid_from, valid_to
--   FROM public.store_offer_batches
--  ORDER BY store, product_id, offer_kind, offer_ref, valid_from;
--
-- -- 2. Both guarded CHECKs landed. EXPECT 2 rows (a missing one = skipped, see
-- --    the WARNING in the run output).
-- SELECT conname, pg_get_constraintdef(oid)
--   FROM pg_constraint
--  WHERE conrelid = 'public.payment_transactions'::regclass
--    AND conname IN ('payment_transactions_provider_check',
--                    'payment_transactions_store_txn_check');
--
-- -- 3. Webhook mapping (what the store backend runs): the batch on sale at
-- --    purchased_at.
-- -- SELECT batch_id FROM public.store_offer_batches
-- --  WHERE store = $1 AND product_id = $2 AND offer_kind = $3 AND offer_ref = $4
-- --    AND valid_from <= $5 AND (valid_to IS NULL OR $5 < valid_to);
--
-- -- 4. ROLLOVER (owner O4; scripts/store/rollover_batch.py does this, after the
-- --    store-side change) — ONE transaction, e.g. pro_t1_a filled → pro_t1_b:
-- -- BEGIN;
-- --   UPDATE public.store_offer_batches SET valid_to = now()
-- --    WHERE batch_id = 'pro_t1_a' AND valid_to IS NULL;
-- --   INSERT INTO public.store_offer_batches (store, product_id, offer_kind, offer_ref, batch_id)
-- --   VALUES ('apple',  'rayhan_pro_monthly_offer', 'intro',           'intro',    'pro_t1_b'),
-- --          ('apple',  'rayhan_pro_monthly_offer', 'promotional',     'pro_t1_b', 'pro_t1_b'),
-- --          ('google', 'pro:monthly',              'developer_offer', 'pro-t1-b', 'pro_t1_b');
-- -- COMMIT;
--
-- -- 5. Once live: the ledger by provider / livemode (revenue = livemode only).
-- SELECT provider, livemode, status, count(*), sum(amount_sar)
--   FROM public.payment_transactions
--  GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
--
-- -- 6. (A1) No store row was ever numbered. EXPECT zero rows.
-- SELECT payment_id, provider, receipt_no FROM public.payment_transactions
--  WHERE receipt_no IS NOT NULL AND COALESCE(provider, 'moyasar') <> 'moyasar';
-- -- 7. (A1) No hole in the receipt series.
-- --    EXPECT last_value = max_receipt_no (or is_called = false on an unused
-- --    series).
-- SELECT q.last_value, q.is_called,
--        (SELECT max(receipt_no) FROM public.payment_transactions) AS max_receipt_no
--   FROM public.payment_receipt_no_seq q;
-- -- 8. (A2) EXPECT the predicate to end with
-- --    AND (COALESCE(provider, 'moyasar'::text) = 'moyasar'::text).
-- SELECT pg_get_indexdef('public.uniq_payment_renewal_period'::regclass);
--
-- ── ROLLBACK ─────────────────────────────────────────────────────────────────
-- -- Only with the store backend rolled back first (it selects these columns
-- -- and calls grant_store_plan), and only while NO store sale exists. After
-- -- that, dropping loses money history, and user_subscriptions rows with
-- -- source apple / google / test_store need a decision first. In THIS order:
-- --   (A3) FIRST, re-run 192 §6.7 (claim_early_adopter_seat) + its COMMENT ON
-- --     FUNCTION: the 194 body selects t.livemode, so dropping that column
-- --     under it would 42703 every claim, web sales included.
-- --   (A1) CREATE OR REPLACE FUNCTION public.assign_payment_receipt_no() with
-- --     114's body (no provider condition), once no store row can reach
-- --     'paid' by UPDATE.
-- --   (A2) rebuild uniq_payment_renewal_period with 132's predicate (temp name
-- --     → drop → rename, as §1c) and re-set 132's COMMENT ON INDEX. This works
-- --     only while no two non-failed store renewal rows share (user_id,
-- --     plan_id, period_start); otherwise the build fails.
-- --   DROP FUNCTION public.grant_store_plan(uuid, text, text, uuid, timestamptz);
-- --   DROP TABLE public.store_crossover_refunds;
-- --   DROP TABLE public.revenuecat_events;
-- --   DROP TABLE public.store_offer_batches;
-- --   ALTER TABLE public.user_subscriptions
-- --     DROP COLUMN store_billing_issue_at,
-- --     DROP COLUMN store_original_transaction_id,
-- --     DROP COLUMN store_product_id;
-- --   DROP INDEX public.idx_payment_store_original_txn;
-- --   DROP INDEX public.uniq_payment_store_txn;
-- --   ALTER TABLE public.payment_transactions
-- --     DROP CONSTRAINT IF EXISTS payment_transactions_store_txn_check,
-- --     DROP CONSTRAINT IF EXISTS payment_transactions_provider_check,
-- --     DROP COLUMN store_price_local, DROP COLUMN store_currency,
-- --     DROP COLUMN store_period_type, DROP COLUMN store_offer_ref,
-- --     DROP COLUMN store_product_id, DROP COLUMN store_original_transaction_id,
-- --     DROP COLUMN store_transaction_id, DROP COLUMN livemode;
-- -- The COMMENTs on payment_transactions.provider and user_subscriptions.source
-- -- stay; they are harmless.
