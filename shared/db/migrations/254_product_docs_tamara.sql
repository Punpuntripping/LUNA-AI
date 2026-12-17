-- ============================================================================
-- Migration 254 — product_docs: Tamara in the assistant's copy of privacy + terms
--
-- Source: owner 2026-12-17 (Tamara opens to everyone; Tamara gets only name,
-- phone, email, the plan and its amount — risk_assessment sent empty). The
-- pages themselves are frontend/content/legal/privacy-ar.md + terms-ar.md
-- (same commit); these rows are the copies the router reads through
-- open_rayhan_page (600 s cache), so they must not contradict the pages.
--
-- Live state 2026-12-17 (SELECT only):
--   privacy — the Moyasar paragraph's last sentence (P_ANCHOR) occurs once;
--             no Tamara mention.
--   terms   — an OLDER copy of the page: payments are clause 8 there (9 on the
--             page) and it has NO yearly-subscription clause at all (pre-existing
--             gap, not this migration's job). The two clause fragments below
--             occur once each. Because that copy has no yearly clause, the
--             Tamara sentence appended here also says a Tamara year does not
--             renew (on the page that is clause 11's own bullet).
--
-- Each fragment is replaced iff still present verbatim, NOTICE otherwise.
-- Old fragments copied from the live rows, never retyped. Latin digits only.
-- IDEMPOTENT: a re-run finds the new text and writes nothing.
--
-- APPLY WITH the frontend that ships the page text (same commit).
-- ROLLBACK: the reverse replace (new → old) of the fragments below.
-- ============================================================================

BEGIN;

DO $$
DECLARE
    -- privacy
    v_p_anchor text := 'ولا يصلنا منها إلا معرّف العملية وحالتها ومبلغها، ولا نحفظ أي بيانات لبطاقتك.';
    v_p_add    text := '**الدفع بالتقسيط عبر تمارا:** إذا اخترت الدفع بالتقسيط عبر **تمارا (Tamara)** في الاشتراك السنوي، نرسل إليها لإتمام الطلب اسمك ورقم جوالك وبريدك الإلكتروني، والخطة ومبلغها. وتُستكمل عملية التقسيط لدى تمارا مباشرة وفق شروطها وسياسة الخصوصية الخاصة بها، ولا يصلنا منها إلا معرّف الطلب وحالته ومبلغه.';
    -- terms
    v_a_old    text := 'جميع العمليات المالية تتم عبر **مُيسّر (Moyasar)**؛';
    v_a_new    text := 'تتم عمليات الدفع بالبطاقة عبر **مُيسّر (Moyasar)**؛';
    v_b_old    text := 'ونحتفظ بسجلّ لكل عملية يشمل المبلغ وحالتها وتواريخها والخطة المشتراة.';
    v_b_new    text := 'ونحتفظ بسجلّ لكل عملية يشمل المبلغ وحالتها وتواريخها والخطة المشتراة. ويُتاح في الاشتراك السنوي الدفع بالتقسيط عبر **تمارا (Tamara)**، وتُسدَّد فيه الأقساط لتمارا مباشرة وفق شروطها، ولا يُجدَّد الاشتراك المدفوع عبرها تلقائيًا.';
    v_live     text;
    v_n        integer;
BEGIN
    IF v_p_add ~ '[٠-٩۰-۹]' OR v_a_new ~ '[٠-٩۰-۹]' OR v_b_new ~ '[٠-٩۰-۹]' THEN
        RAISE EXCEPTION '254: new text carries Arabic-Indic digits (Latin digits only)';
    END IF;

    -- ── privacy ──────────────────────────────────────────────────────────
    SELECT content_md INTO v_live FROM public.product_docs WHERE doc_key = 'privacy';
    IF NOT FOUND THEN
        RAISE NOTICE '254: no product_docs row privacy — skipped.';
    ELSIF position(v_p_add IN v_live) > 0 THEN
        RAISE NOTICE '254: privacy — Tamara paragraph already present (re-run).';
    ELSIF (length(v_live) - length(replace(v_live, v_p_anchor, ''))) = length(v_p_anchor) THEN
        v_live := replace(v_live, v_p_anchor, v_p_anchor || E'\n\n' || v_p_add);
        UPDATE public.product_docs SET content_md = v_live, updated_at = now()
         WHERE doc_key = 'privacy';
        RAISE NOTICE '254: privacy — Tamara paragraph added.';
    ELSE
        RAISE NOTICE '254: privacy — Moyasar paragraph changed since 2026-12-17; NOT edited, edit by hand.';
    END IF;

    -- ── terms ────────────────────────────────────────────────────────────
    SELECT content_md INTO v_live FROM public.product_docs WHERE doc_key = 'terms';
    IF NOT FOUND THEN
        RAISE NOTICE '254: no product_docs row terms — skipped.';
        RETURN;
    END IF;

    IF position(v_a_new IN v_live) > 0 THEN
        RAISE NOTICE '254: terms — card-payments sentence already new (re-run).';
    ELSIF (length(v_live) - length(replace(v_live, v_a_old, ''))) = length(v_a_old) THEN
        v_live := replace(v_live, v_a_old, v_a_new);
        RAISE NOTICE '254: terms — card-payments sentence replaced.';
    ELSE
        RAISE NOTICE '254: terms — payments sentence changed since 2026-12-17; NOT replaced, edit by hand.';
    END IF;

    IF position(v_b_new IN v_live) > 0 THEN
        RAISE NOTICE '254: terms — Tamara sentence already present (re-run).';
    ELSIF (length(v_live) - length(replace(v_live, v_b_old, ''))) = length(v_b_old) THEN
        v_live := replace(v_live, v_b_old, v_b_new);
        RAISE NOTICE '254: terms — Tamara sentence appended.';
    ELSE
        RAISE NOTICE '254: terms — record sentence changed since 2026-12-17; NOT extended, edit by hand.';
    END IF;

    UPDATE public.product_docs
       SET content_md = v_live, updated_at = now()
     WHERE doc_key = 'terms' AND content_md IS DISTINCT FROM v_live;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    RAISE NOTICE '254: terms rows written: %', v_n;

    -- self-test: each new fragment at most once, no old payments sentence left
    SELECT content_md INTO v_live FROM public.product_docs WHERE doc_key = 'terms';
    IF (length(v_live) - length(replace(v_live, v_b_new, ''))) > length(v_b_new) THEN
        RAISE EXCEPTION '254: the Tamara sentence appears more than once';
    END IF;
    IF position(v_a_old IN v_live) > 0 THEN
        RAISE EXCEPTION '254: the old "all payments via Moyasar" sentence is still there';
    END IF;
    SELECT content_md INTO v_live FROM public.product_docs WHERE doc_key = 'privacy';
    IF (length(v_live) - length(replace(v_live, v_p_add, ''))) > length(v_p_add) THEN
        RAISE EXCEPTION '254: the privacy Tamara paragraph appears more than once';
    END IF;
END $$;

COMMIT;
