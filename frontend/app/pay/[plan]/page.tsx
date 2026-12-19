"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  AlertTriangle,
  CalendarClock,
  Info,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Smartphone,
} from "lucide-react";
import type { AppStore, ErrorCode } from "@/lib/contracts";
import { paymentsApi } from "@/lib/api";
import { flushAnalytics, track } from "@/lib/analytics/client";
import {
  MOYASAR_APPLEPAY_VALIDATE_URL,
  MOYASAR_FORM_ELEMENT_ID,
  loadMoyasarForm,
  type MoyasarPayment,
} from "@/lib/moyasar";
import {
  PAYMENT_TRUST_NOTE,
  YEARLY_LABEL,
  billingTermFromSearch,
  findPricingPlan,
  formatHalalas,
  formatSar,
  offerCampaignView,
  offerSlugFromSearch,
  promoBillingNoteFor,
  yearlyCheckoutView,
} from "@/lib/pricing";
import {
  PAYMENT_UPCOMING_PLAN_PENDING,
  STORE_NAMES,
  STORE_RENEWAL_OFF_STEPS,
  SUBSCRIPTION_MANAGED_BY_STORE,
  formatStoreSwitchDate,
  storeManagingPlan,
} from "@/lib/store-billing";
import { useCheckout, useSubscriptionState } from "@/hooks/use-payments";
import type { BillingTerm, UpcomingPlan } from "@/types";
import { Button } from "@/components/ui/button";
import { RiyalSymbol } from "@/components/icons/RiyalSymbol";
import { PromoTermsLink } from "@/components/pricing/PromoTermsLink";
import { TamaraOption } from "@/components/pricing/TamaraOption";
import {
  INTRO_OFFER_COPY,
  introOfferScheduleRows,
  parseOfferTerms,
  termsFromCheckoutPromo,
} from "@/components/promo/intro-offer-content";

/**
 * Checkout — `/pay/{plan}`.
 *
 * Sequence, and every step of it matters:
 *   1. `POST /payments/checkout {plan_id}` → the server computes the amount from
 *      `plans.price_sar` (minus any prorated upgrade credit) and inserts an
 *      `initiated` row. NO AMOUNT IS SENT FROM HERE, ever.
 *   2. Load the pinned moyasar.js bundle (CDN, CSP-gated).
 *   2b. IF the plan renews: render the server's disclosure verbatim as a plain
 *      reminder above the form, and pass `save_card`. There is NO checkbox and
 *      nothing to wait for (owner, 2026-08-12) — the affirmative act is
 *      completing the purchase after being shown the reminder, and the backend
 *      stamps the consent artefact at capture. See `capture_payment_method`.
 *   3. `Moyasar.init` with `metadata.payment_id` — the thread that lets the
 *      webhook and the callback both find our row.
 *   4. `on_completed` POSTs the Moyasar id to `/verify` BEFORE the 3DS redirect,
 *      because 3DS is a full-page navigation that destroys this component
 *      (plan trap 9). After that call, an abandoned redirect is still
 *      recoverable — we hold the id server-side.
 *
 * The two confirmation paths (this redirect, and the server-to-server webhook)
 * are independent and both idempotent. Neither alone is sufficient.
 *
 * «سنوي» — `/pay/{plan}?term=yearly` (yearly_and_extra_usage.md §4). The query
 * only decides what step 1 ASKS for (`billing_term: "yearly"`); everything on
 * screen comes from the row the server answers with (`yearlyCheckoutView`). A
 * row that comes back NOT yearly (an older backend ignoring the field) is
 * never sold as one: the page refuses to mount the form rather than charge a
 * month under a yearly heading. A running yearly term answers anything but a
 * higher yearly plan with 409 `PAYMENT_YEARLY_ACTIVE`, whose Arabic detail is
 * the error text.
 *
 * `&offer=<slug>` (a message-only yearly offer, new_year_offer.md §2) likewise
 * only ASKS: the server prices the row and answers in `offer_campaign`, which
 * renames the two offer lines (`ok`) or puts a neutral note above the summary
 * (`offerCampaignView`). No `offer_campaign` = the page exactly as before.
 */
/** 409 from checkout while a yearly term runs (yearly_and_extra_usage.md §3). */
const PAYMENT_YEARLY_ACTIVE: ErrorCode = "PAYMENT_YEARLY_ACTIVE";

// Next.js App Router requires a default export for page files.
// eslint-disable-next-line import/no-default-export
export default function PayPlanPage() {
  const params = useParams<{ plan: string }>();
  const planId = params.plan;
  const plan = findPricingPlan(planId ?? "");

  const checkout = useCheckout();
  const { mutate: startCheckout, data: session } = checkout;

  // `?term=yearly`, read once after mount — the idiom of /pay/callback (no
  // useSearchParams, no Suspense bail-out). Step 1 waits for it: the checkout
  // fires exactly once and must ask for the right term the first time.
  //
  // `?offer=<slug>` (a message-only yearly offer, new_year_offer.md §2) is read
  // in the SAME effect, before the term, so both land in one commit and the
  // first checkout already carries it. It only asks; the server answers in
  // `offer_campaign`.
  const [term, setTerm] = useState<BillingTerm | null>(null);
  const [offer, setOffer] = useState<string | null>(null);
  useEffect(() => {
    setOffer(offerSlugFromSearch(window.location.search));
    setTerm(billingTermFromSearch(window.location.search));
  }, []);
  const requestedYearly = term === "yearly";
  // Yearly is sold for pro / pro_plus / max only (the catalog's `yearly`
  // block). Basic with `?term=yearly` still asks the server, which refuses it
  // in Arabic — the page never invents its own refusal.
  const yearlyView = yearlyCheckoutView(session);
  // The offer's verdict: renames the two offer lines (`ok`) or explains why
  // the ordinary yearly price is shown. Null = the page exactly as without it.
  const campaignView = offerCampaignView(session);
  // The server answered with a row that is NOT yearly although yearly was
  // asked for: do not sell it under this URL.
  const termMismatch = Boolean(requestedYearly && session && !yearlyView);

  // A plan billed by the App Store / Google Play (mobile Phase 4b). Since 255
  // (owner 2026-12-19) this page sells over it ONCE the store renewal is off:
  // the plan bought here then waits and starts when the app plan ends
  // (`session.starts_at`). Until then it sells nothing and shows how to turn
  // the renewal off. Either signal is enough:
  //   - the subscription read says `managed_by` apple / google with renewal
  //     still on. It runs in parallel with the checkout, so a normal purchase
  //     never waits on it;
  //   - the server refuses the checkout with `SUBSCRIPTION_MANAGED_BY_STORE`.
  //     That guard is the authoritative one (it re-reads the store live), so a
  //     session it DID open wins over a stale read.
  // A plan already waiting (`upcoming_plan`, or 409
  // `PAYMENT_UPCOMING_PLAN_PENDING`) sells nothing either: one at a time.
  // An older backend sends none of these, and the page works as it always has.
  const subscriptionRead = useSubscriptionState(Boolean(plan));
  const subscriptionState = subscriptionRead.data;
  const managingStore = storeManagingPlan(subscriptionState?.managed_by);
  const storeRenewalOff = Boolean(subscriptionState?.renewal_cancelled_at);
  const upcomingPlan = subscriptionState?.upcoming_plan ?? null;
  const refusedByStore =
    checkout.error?.code === SUBSCRIPTION_MANAGED_BY_STORE;
  const refusedUpcoming =
    checkout.error?.code === PAYMENT_UPCOMING_PLAN_PENDING;
  // What the read alone says before any checkout: don't open one at all.
  const blockedBeforeCheckout =
    (managingStore !== null && !storeRenewalOff) || upcomingPlan !== null;
  const storeRenewalOn =
    refusedByStore || (!session && managingStore !== null && !storeRenewalOff);
  const hasUpcoming = refusedUpcoming || (!session && upcomingPlan !== null);
  const storeManaged = storeRenewalOn || hasUpcoming;
  const startsOn = formatStoreSwitchDate(session?.starts_at);

  // «أوقفت التجديد» on the notice: ask the server again. Its checkout
  // re-reads the store live, so a renewal turned off a moment ago — before
  // the store's own notice reached us — already counts.
  const recheckStore = () => {
    if (!plan || term === null) return;
    startedRef.current = true;
    checkout.reset();
    void subscriptionRead.refetch();
    startCheckout({
      planId: plan.id,
      billingTerm: term,
      offer: term === "yearly" ? offer : null,
    });
  };

  const startedRef = useRef(false);
  const mountedRef = useRef(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [formLoading, setFormLoading] = useState(false);

  // Does this purchase renew — and therefore show the reminder and tokenize?
  //
  // Two conditions, both from the server: it said the plan renews, AND it
  // supplied the disclosure to show. A flag with no text is a backend bug, and
  // the safe degradation is a plain one-time purchase — the page then behaves
  // exactly as it did before this feature and, crucially, never passes
  // `save_card`, so no credential is stored under a disclosure nobody saw.
  //
  // ⚠ The text is rendered VERBATIM and never composed here. The backend hashes
  // its own copy as the consent artefact; a sentence invented client-side could
  // never be proven against that hash.
  const disclosure = session?.recurring_disclosure_ar?.trim() || null;
  const requiresConsent = Boolean(
    session?.requires_recurring_consent && disclosure,
  );

  // Step 1 — open the checkout exactly once.
  //
  // The ref guard is load-bearing, not defensive dressing: every call inserts a
  // `payment_transactions` row, and React StrictMode double-invokes effects in
  // development. Without it, every dev visit to this page leaves an orphan
  // `initiated` row and a second Moyasar payment could be created against it.
  //
  // Skipped while the subscription read already (e.g. from the query cache)
  // names a store. If a fresh read clears that, this effect runs again and
  // opens the checkout then.
  useEffect(() => {
    if (!plan || term === null || startedRef.current || blockedBeforeCheckout) return;
    startedRef.current = true;
    startCheckout({
      planId: plan.id,
      billingTerm: term,
      // A yearly offer only — a monthly checkout never carries one.
      offer: term === "yearly" ? offer : null,
    });
  }, [plan, term, offer, startCheckout, blockedBeforeCheckout]);

  // Steps 2–4 — mount the form once the server has answered. Never for a
  // store-managed plan: the notice below replaces the form's mount node.
  useEffect(() => {
    if (!session || mountedRef.current || storeManaged || termMismatch) return;
    mountedRef.current = true;

    let cancelled = false;
    setFormLoading(true);

    void (async () => {
      try {
        const moyasar = await loadMoyasarForm();
        if (cancelled) return;

        // ⚠ Apple Pay must be CAPABILITY-GATED, not merely configured. Verified
        // on prod 2026-08-04: with `methods: [...,'applepay']` in a browser
        // without `ApplePaySession`, moyasar.js 1.19.0 does not skip the method
        // — it dies mid-render ("Element: null is not a valid element") and the
        // ENTIRE form, card fields included, never appears. Same init without
        // 'applepay' renders fine. So the method is included only where Apple
        // hardware can actually use it (Safari exposes ApplePaySession) AND the
        // server says the merchant side is ready (`applepay_enabled`, off while
        // the Moyasar Apple Pay domain registration is pending — a capable
        // Safari would otherwise render a button that dies at merchant
        // validation).
        const canApplePay =
          session.applepay_enabled &&
          typeof window.ApplePaySession !== "undefined" &&
          window.ApplePaySession.canMakePayments();

        // ⚠ The NODE, never an id selector: moyasar.js clobbers the
        // container's id during mount and lazily re-resolves the selector —
        // an id string self-destructs mid-render (see MoyasarInitOptions).
        const mountNode = document.getElementById(MOYASAR_FORM_ELEMENT_ID);
        if (!mountNode) {
          // The session just rendered the div in this same commit; missing it
          // means the tree unmounted mid-flight. Treat as load failure.
          throw new Error("moyasar mount node missing");
        }

        moyasar.init({
          element: mountNode,
          // ⚠ HALALAS, straight from the server. Never `price * 100` here.
          amount: session.amount_halalas,
          currency: "SAR",
          description: session.description,
          publishable_api_key: session.publishable_key,
          callback_url: session.callback_url,
          metadata: { payment_id: session.payment_id },
          // STC Pay is excluded by omission (decision 2026-08-03) — `methods`
          // is an allowlist, so re-adding it later is one array entry.
          methods: canApplePay ? ["creditcard", "applepay"] : ["creditcard"],
          supported_networks: ["mada", "visa", "mastercard"],
          language: "ar",
          // Tokenize only where the server said the plan renews AND supplied
          // the reminder text — which is rendered above, so no card is ever
          // stored under a disclosure the buyer never saw. The consent artefact
          // itself is stamped server-side at capture, from the completed
          // purchase. `basic` never gets here: the server does not set the flag
          // for a plan that cannot renew, and storing a credential with no
          // purpose is exactly what PDPL data-minimisation forbids.
          //
          // ⚠ The SAME rule applies to the wallet, via `apple_pay.save_card`
          // below — see the comment there. These two gates were disjoint until
          // 2026-09-23 and that is precisely what the Apple Pay non-renewal
          // defect was.
          ...(requiresConsent ? { credit_card: { save_card: true } } : {}),
          ...(canApplePay
            ? {
                apple_pay: {
                  country: "SA",
                  // ⚠ ASCII ONLY — «ريحان» here is a 400 and a dead payment
                  // sheet. moyasar.js forwards this label as `display_name` to
                  // /v1/applepay/initiate, and Moyasar validates it: "Invalid
                  // display name, only ASCII is supported." (verified against
                  // their live API 2026-08-18 — the Arabic label was why every
                  // Apple Pay sheet closed within a second of opening; the SDK
                  // gets the 400, aborts the ApplePaySession, and the sheet
                  // vanishes with no visible error). This is the merchant name
                  // Apple shows on the sheet; the rest of the page keeps the
                  // Arabic brand.
                  label: "Rayhan",
                  // Moyasar's own endpoint, called straight from the browser —
                  // their documented integration. NOT a route of ours; see
                  // MOYASAR_APPLEPAY_VALIDATE_URL for why proxying it through
                  // our origin silently killed every Apple Pay payment.
                  validate_merchant_url: MOYASAR_APPLEPAY_VALIDATE_URL,
                  // The wallet half of tokenization, gated on BOTH conditions:
                  // Apple Pay is offered here, and the server said this plan
                  // renews. Until 2026-09-23 `save_card` lived only in
                  // `credit_card` while this object was gated on `canApplePay`
                  // alone — two spreads that never met — so every Apple Pay
                  // buyer on pro/max paid, got no stored token, and was never
                  // a renewal candidate. Nobody was warned: the capture logs
                  // "nothing stored" at INFO and the sweep skips them.
                  //
                  // `requiresConsent` is not optional decoration here. It is
                  // the same PDPL data-minimisation line the card path holds:
                  // a plan that cannot renew has no business leaving a
                  // chargeable credential behind, and the buyer has only seen
                  // the renewal reminder when the server sent one.
                  ...(requiresConsent ? { save_card: true } : {}),
                },
              }
            : {}),
          on_completed: async (payment: MoyasarPayment) => {
            // Fire-and-forget by design. A failure here must NOT abort the
            // payment: the form treats a rejected `on_completed` as a failed
            // checkout, and the webhook plus the callback-page verify both
            // still reach the same grant path. Losing this call costs us the
            // early id binding, nothing more.
            try {
              await paymentsApi.verify(payment.id);
            } catch {
              // Swallowed on purpose — see above.
            }
          },
          // ⚠ `async` IS LOAD-BEARING, not style. moyasar.js 2.x validates both
          // callbacks and REFUSES TO RENDER THE FORM otherwise — it checks
          // `constructor.name === "AsyncFunction" || String(fn).startsWith("async")`
          // and, on failure, replaces the entire form with its own red
          // «Form configuration issue!» panel. A plain arrow here took the whole
          // checkout down on every device for the life of one deploy
          // (2026-09-23); 1.19.0 had no such check, so the migration surfaced it.
          // Verified against the live 2.2.13 bundle: identical config with a
          // plain arrow logs "On failure must be a promise based callback", with
          // `async` it validates clean. The build preserves `async` (the emitted
          // chunk shows `on_completed:async e=>`), so this survives minification.
          // Nothing here awaits — the async keyword alone is the contract.
          on_failure: async (error: unknown) => {
            // The raw failure object, shipped home. moyasar.js hands this
            // callback the ACTUAL reason a payment died — a fetch TypeError, a
            // non-ok Response, a cancel string, or null — and then we show one
            // generic Arabic banner and the reason evaporates. On an iPhone
            // (no devtools, no Web Inspector without a Mac) that reason is
            // unobtainable any other way; this is how the Apple-Pay
            // sheet-closes-instantly report gets diagnosed. `run_failed` is
            // already in the backend taxonomy; `stage` scopes it so chat-run
            // queries can filter it out. Shape probe, not prose: `kind`
            // distinguishes the four failure shapes, `status` is only present
            // when Moyasar answered non-ok.
            try {
              const e = error as
                | { name?: unknown; message?: unknown; status?: unknown }
                | null
                | undefined;
              track("run_failed", {
                stage: "moyasar_form",
                applepay_offered: canApplePay,
                kind: error === null ? "null" : typeof error,
                name: typeof e?.name === "string" ? e.name : undefined,
                status: typeof e?.status === "number" ? e.status : undefined,
                detail:
                  typeof error === "string"
                    ? error.slice(0, 200)
                    : typeof e?.message === "string"
                      ? (e.message as string).slice(0, 200)
                      : String(error).slice(0, 200),
              });
              // The sheet just died; the tab may die next. Don't wait for the
              // debounce.
              flushAnalytics();
            } catch {
              // Diagnostics must never break the error banner.
            }
            // Method-neutral on purpose. This callback fires for the Apple Pay
            // sheet too — merchant validation, a cancelled sheet, a declined
            // wallet charge — and an Apple Pay buyer never typed a card
            // number, so «تأكد من بيانات البطاقة» (the old copy) told them to
            // check a field that was never on their screen. The banner is the
            // ONLY thing they see; the real reason goes to `track` above.
            setFormError(
              "تعذّر إتمام الدفع. تحقّق من وسيلة الدفع ثم حاول مرة أخرى.",
            );
          },
        });
        if (!cancelled) setFormLoading(false);
      } catch {
        if (!cancelled) {
          setFormLoading(false);
          setFormError(
            "تعذّر تحميل نموذج الدفع. تحقق من اتصالك ثم أعد تحميل الصفحة.",
          );
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [session, requiresConsent, storeManaged, termMismatch]);

  if (!plan) {
    return (
      <div
        className="flex flex-col items-center gap-4 py-16 text-center"
        data-testid="pay-unknown-plan"
      >
        <AlertTriangle className="h-8 w-8 text-destructive" />
        <p className="text-sm text-foreground">
          هذه الباقة غير موجودة.
        </p>
        <Link
          href="/pricing"
          className="text-sm font-medium text-primary underline-offset-4 hover:underline"
        >
          استعرض الباقات المتاحة
        </Link>
      </div>
    );
  }

  if (storeManaged) {
    // Refused by the server before the read answered: wait for the read, so
    // the notice names the right store (or the waiting plan) instead of
    // changing its wording.
    if (!managingStore && !upcomingPlan && subscriptionRead.isPending) {
      return (
        <div className="flex items-center justify-center gap-3 py-16">
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
          <span className="text-sm text-muted-foreground">جارٍ التحميل…</span>
        </div>
      );
    }
    if (hasUpcoming) return <UpcomingPlanNotice upcoming={upcomingPlan} />;
    return (
      <StoreManagedNotice
        store={managingStore}
        rechecking={checkout.isPending}
        stillOn={refusedByStore}
        onRecheck={recheckStore}
      />
    );
  }

  // Wire format is a 2-dp string ("77.91") — Number() before comparing.
  const creditSar = Number(session?.credit_sar ?? 0);
  const hasCredit = creditSar > 0;

  // The profession offer (Pro tier 1) — the server priced THIS row by it
  // (`amount_halalas` already is the offer price). The block below only
  // explains that number and the step-up after it; every figure, and the
  // number of months, is the server's. `parseOfferTerms` reads the current
  // `offer_sar`/`offer_months` keys and falls back to the legacy first-month
  // keys of an older backend; a partial block is ignored rather than
  // half-rendered.
  // A yearly row carries no promo / intro (the server never stamps one on it);
  // ignored outright so a stray block cannot put a monthly schedule under a
  // yearly price.
  const introOfferTerms = yearlyView
    ? null
    : parseOfferTerms(session?.intro_offer);
  // Any other promotional quote (any plan, any price tier). Same rows, same
  // wording, via the same normalised terms. The profession offer wins when
  // both arrive — it is the more specific explanation of the same number.
  const promoTerms =
    introOfferTerms || yearlyView
      ? null
      : termsFromCheckoutPromo(session?.promo);
  const offerTerms = introOfferTerms ?? promoTerms;
  // Basic's offer is one payment and nothing after it, so the schedule rows
  // («بعد 30 يوماً، ثم كل 30 يوماً») would describe a renewal that does not exist.
  const oneTimeOffer = Boolean(promoTerms && plan.promoOncePerUser);
  // Only the profession offer's FIRST payment is non-refundable; a plain promo
  // keeps the 24h refund unless the server says otherwise.
  const nonRefundable = Boolean(session?.non_refundable || introOfferTerms);

  const headerNote = yearlyView
    ? (campaignView?.headerNote ?? yearlyView.headerNote)
    : requestedYearly
      ? YEARLY_LABEL
      : introOfferTerms
        ? INTRO_OFFER_COPY.billingNote(introOfferTerms)
        : promoTerms
          ? promoBillingNoteFor(plan, promoTerms.offer_months)
          : plan.billingNote;

  return (
    <div className="flex flex-col gap-8" data-testid="pay-page">
      <header className="flex flex-col gap-1">
        <h1 className="text-2xl font-bold text-foreground">
          إتمام الاشتراك — باقة {plan.nameAr}
        </h1>
        <p className="text-sm text-muted-foreground">{headerNote}</p>
      </header>

      {/* 255: bought during an App Store / Google Play plan whose renewal is
          off. Nothing is credited or refunded — the new plan simply starts
          when the app plan ends, and the server stamped that date. */}
      {startsOn && (
        <div
          className="flex items-start gap-3 rounded-xl border border-primary/30 bg-primary/5 px-4 py-3.5"
          data-testid="pay-starts-at"
        >
          <CalendarClock
            className="mt-0.5 h-4 w-4 shrink-0 text-primary"
            aria-hidden="true"
          />
          <p className="text-sm leading-relaxed text-foreground">
            يبدأ اشتراكك الجديد في {startsOn}، عند انتهاء اشتراكك الحالي في
            التطبيق. يبقى اشتراكك في التطبيق فعّالاً حتى ذلك اليوم.
          </p>
        </div>
      )}

      {/* A message-only offer was asked for but not granted (ended, another
          account or plan, already used): the price below is the ordinary
          yearly one, and this says why. Neutral, not an error — the purchase
          itself is fine. Never a date. */}
      {campaignView?.notice && (
        <div
          className="flex items-start gap-3 rounded-xl border border-border bg-surface-2/70 px-4 py-3.5"
          data-testid="pay-offer-campaign-notice"
        >
          <Info
            className="mt-1 h-4 w-4 shrink-0 text-muted-foreground"
            aria-hidden="true"
          />
          <p className="text-sm leading-relaxed text-text-secondary">
            {campaignView.notice}
          </p>
        </div>
      )}

      {/* Order summary. When a prorated upgrade credit applies, the charged
          amount is what gets the visual weight — the catalog price is context,
          the number on the card is what the user is agreeing to. */}
      <section className="flex flex-col gap-3 rounded-2xl border border-border bg-card p-5">
        {yearlyView ? (
          <>
            {/* Yearly: the list price (struck while the first-year offer
                applies) and the offer, both from the row. */}
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-sm text-muted-foreground">
                سعر الاشتراك السنوي
              </span>
              <span
                className={
                  yearlyView.offer
                    ? "flex items-center gap-1 text-sm tabular-nums text-muted-foreground"
                    : "flex items-center gap-1 text-sm tabular-nums text-foreground"
                }
              >
                {yearlyView.offer && <span className="sr-only">بدلاً من</span>}
                <span className={yearlyView.offer ? "line-through" : undefined}>
                  {yearlyView.listSar}
                </span>
                <RiyalSymbol className="h-3.5 w-auto" />
              </span>
            </div>
            {yearlyView.offer && yearlyView.offerSar && (
              <div
                className="flex items-baseline justify-between gap-3"
                data-testid="pay-yearly-offer-price"
              >
                <span className="text-sm font-medium text-primary">
                  {campaignView?.offerPriceLabel ?? "سعر العرض للسنة الأولى"}
                </span>
                <span className="flex items-center gap-1 text-sm font-medium tabular-nums text-primary">
                  {yearlyView.offerSar}
                  <RiyalSymbol className="h-3.5 w-auto" />
                </span>
              </div>
            )}
          </>
        ) : (
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-sm text-muted-foreground">سعر الباقة</span>
            <span
              className={
                offerTerms
                  ? "flex items-center gap-1 text-sm tabular-nums text-muted-foreground"
                  : "flex items-center gap-1 text-sm tabular-nums text-foreground"
              }
            >
              {offerTerms ? (
                <>
                  <span className="sr-only">بدلاً من</span>
                  <span className="line-through">
                    {formatSar(offerTerms.list_sar)}
                  </span>
                </>
              ) : (
                plan.price
              )}
              <RiyalSymbol className="h-3.5 w-auto" />
            </span>
          </div>
        )}

        {offerTerms && (
          <div
            className="flex items-baseline justify-between gap-3"
            data-testid={
              introOfferTerms ? "pay-intro-offer-price" : "pay-promo-price"
            }
          >
            <span className="text-sm font-medium text-primary">
              {oneTimeOffer
                ? INTRO_OFFER_COPY.oneTimeOfferPriceLabel
                : INTRO_OFFER_COPY.offerPriceLabel(offerTerms)}
            </span>
            <span className="flex items-center gap-1 text-sm font-medium tabular-nums text-primary">
              {formatSar(offerTerms.offer_sar)}
              <RiyalSymbol className="h-3.5 w-auto" />
            </span>
          </div>
        )}

        {hasCredit && (
          <div
            className="flex items-baseline justify-between gap-3"
            data-testid="pay-upgrade-credit"
          >
            <span className="text-sm text-muted-foreground">
              خصم القيمة المتبقية من باقتك الحالية
            </span>
            <span className="flex items-center gap-1 text-sm tabular-nums text-success-fg">
              −{formatSar(creditSar)}
              <RiyalSymbol className="h-3.5 w-auto" />
            </span>
          </div>
        )}

        <div className="mt-1 flex items-end justify-between gap-3 border-t border-border pt-3">
          <span className="text-sm font-semibold text-foreground">
            المبلغ المستحق
          </span>
          <span
            className="flex items-center gap-1.5 text-3xl font-bold leading-none tabular-nums text-foreground"
            data-testid="pay-amount-due"
          >
            {session ? formatHalalas(session.amount_halalas) : "—"}
            <RiyalSymbol className="h-6 w-auto" />
          </span>
        </div>

        {/* The step-up, under the amount due and in the same figures the
            server's disclosure states. For a promo that steps up from 19.90 to
            94.90 on a saved card this block is part of the disclosure, not
            decoration (pricing_campaigns_v2 §4; profession_intro_offer §3.3 /
            §4.5). The promo-terms link travels with the promo price, as on
            every other surface that shows one. */}
        {offerTerms && (
          <div
            className="flex flex-col gap-2 border-t border-border pt-3"
            data-testid={
              introOfferTerms ? "pay-intro-offer-schedule" : "pay-promo-schedule"
            }
          >
            {!oneTimeOffer && (
              <>
                <span className="text-xs font-semibold text-muted-foreground">
                  {INTRO_OFFER_COPY.scheduleHeading}
                </span>
                {introOfferScheduleRows(offerTerms).map((row) => (
                  <div
                    key={row.label}
                    className="flex items-baseline justify-between gap-3"
                  >
                    <span className="text-sm text-muted-foreground">
                      {row.label}
                    </span>
                    <span className="flex items-center gap-1 text-sm tabular-nums text-foreground">
                      {row.amount}
                      <RiyalSymbol className="h-3.5 w-auto" />
                    </span>
                  </div>
                ))}
              </>
            )}
            <PromoTermsLink className="w-fit" />
          </div>
        )}

        {/* The general refund terms stay off this page (see the footer note),
            but a purchase that CANNOT be refunded has to say so before the card
            is entered — the 24h window the user may know from elsewhere does
            not apply to it. */}
        {nonRefundable && (
          <p
            className="text-xs font-medium text-foreground"
            data-testid="pay-non-refundable"
          >
            {oneTimeOffer
              ? INTRO_OFFER_COPY.oneTimeNonRefundable
              : INTRO_OFFER_COPY.nonRefundable}
          </p>
        )}

        {/* ⚠ THE CONSENT LAYOUT — keep these two lines LAST in the summary.
            The renewal disclosure below is hashed verbatim and deliberately
            states no amount and no cadence; the page states them, directly
            above it (payment_method_service.recurring_disclosure_ar). For a
            yearly row that is the term and the renewal amount. The offer's
            conditions link sits above them, with the offer. */}
        {yearlyView && (
          <div
            className="flex flex-col gap-1.5 border-t border-border pt-3"
            data-testid="pay-yearly-term"
          >
            {yearlyView.offer && <PromoTermsLink className="mb-1 w-fit" />}
            <p className="text-sm text-foreground">{yearlyView.termLine}</p>
            <p
              className="text-sm text-foreground"
              data-testid="pay-yearly-renewal"
            >
              {yearlyView.renewLine}
            </p>
          </div>
        )}
      </section>

      {/* Yearly was asked for but the row is not yearly (an older backend
          ignored `billing_term`): no form, no charge under this heading. */}
      {termMismatch && (
        <div
          className="flex items-start gap-3 rounded-xl border border-destructive/30 bg-destructive/5 p-4"
          data-testid="pay-yearly-unavailable"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
          <div className="flex flex-col gap-2">
            <p className="text-sm text-destructive">
              الاشتراك السنوي غير متاح حالياً. حاول لاحقاً أو اختر الاشتراك
              الشهري.
            </p>
            <Link
              href="/pricing"
              className="text-xs font-medium text-primary underline-offset-4 hover:underline"
            >
              العودة إلى الباقات
            </Link>
          </div>
        </div>
      )}

      {/* Checkout failed to open — the server's Arabic message is the primary
          text; the fallbacks below only cover a body we could not parse. */}
      {checkout.isError && (
        <div
          className="flex items-start gap-3 rounded-xl border border-destructive/30 bg-destructive/5 p-4"
          data-testid="pay-checkout-error"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
          <div className="flex flex-col gap-2">
            <p className="text-sm text-destructive">
              {checkout.error?.message ||
                (checkout.error?.status === 503
                  ? "الدفع غير متاح حالياً. حاول مرة أخرى بعد قليل."
                  : "تعذّر بدء عملية الدفع. حاول مرة أخرى.")}
            </p>
            {/* A running yearly term (409 PAYMENT_YEARLY_ACTIVE): the detail
                above says only a HIGHER yearly plan can be bought now, so the
                way out is the yearly plans, not the monthly ones. */}
            <Link
              href={
                checkout.error?.code === PAYMENT_YEARLY_ACTIVE
                  ? "/pricing?term=yearly"
                  : "/pricing"
              }
              className="text-xs font-medium text-primary underline-offset-4 hover:underline"
            >
              {checkout.error?.code === PAYMENT_YEARLY_ACTIVE
                ? "عرض الباقات السنوية"
                : "العودة إلى الباقات"}
            </Link>
          </div>
        </div>
      )}

      {(checkout.isPending || term === null) && (
        <div className="flex items-center justify-center gap-3 py-10">
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
          <span className="text-sm text-muted-foreground">
            جارٍ تجهيز عملية الدفع…
          </span>
        </div>
      )}

      {/* The renewal reminder — a line, not a box (owner, 2026-08-12).
          Still ABOVE the card fields: the disclosure has to be readable before
          a card is entered for completing the purchase to mean anything as
          consent. Rendered verbatim; never composed here. */}
      {session && !termMismatch && requiresConsent && disclosure && (
        <p
          className="flex items-start gap-2 text-sm leading-relaxed text-muted-foreground"
          data-testid="recurring-consent-disclosure"
        >
          <RefreshCw className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
          <span className="whitespace-pre-line">{disclosure}</span>
        </p>
      )}

      {/* The Moyasar form replaces this node's contents. It must stay mounted
          for the whole visit — re-rendering it away would drop the live form,
          so never make this subtree conditional on anything that changes
          mid-visit. A remounted form is a dead form. */}
      {session && !termMismatch && (
        <section className="flex flex-col gap-4">
          {formLoading && (
            <div className="flex items-center justify-center gap-3 py-6">
              <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
              <span className="text-sm text-muted-foreground">
                جارٍ تحميل نموذج الدفع…
              </span>
            </div>
          )}

          <div
            id={MOYASAR_FORM_ELEMENT_ID}
            className="mysr-form"
            data-testid="moyasar-form"
          />

          {formError && (
            <div
              className="flex items-start gap-3 rounded-xl border border-destructive/30 bg-destructive/5 p-4"
              data-testid="pay-form-error"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
              <div className="flex flex-col gap-2">
                <p className="text-sm text-destructive">{formError}</p>
                <Button
                  variant="outline"
                  size="sm"
                  className="w-fit"
                  onClick={() => window.location.reload()}
                  data-testid="pay-form-retry"
                >
                  إعادة المحاولة
                </Button>
              </div>
            </div>
          )}
        </section>
      )}

      {/* «تمارا» (247, tamara_bnpl.md) — a YEARLY row only, and only when the
          server offers it to this user. Below the card form, never instead of
          it: the card stays the first way to pay. */}
      {session?.tamara_available && yearlyView && !termMismatch && !storeManaged && plan && (
        <TamaraOption
          planId={plan.id}
          offer={offer}
          amountHalalas={session.amount_halalas}
          widget={session.tamara_widget ?? null}
        />
      )}

      {/* Refund terms are deliberately NOT here (owner, 2026-08-04): shown
          only at the refund action itself (PaymentHistoryPanel, the «سجل المدفوعات» tab), where they
          can't be misread as a general anytime-refund promise. */}
      <footer className="flex flex-col gap-2 border-t border-border pt-5">
        <p className="flex items-start gap-2 text-xs leading-relaxed text-muted-foreground">
          <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
          <span>{PAYMENT_TRUST_NOTE}</span>
        </p>
      </footer>
    </div>
  );
}

/**
 * Shown instead of the checkout while the App Store / Google Play bill the
 * plan AND its renewal is still on. Since 255 (owner 2026-12-19) the way
 * through is to turn the store renewal off: the plan bought here then starts
 * when the app plan ends. No price, no form until then. The layout's header
 * (home link + «العودة إلى الباقات») stays as the way out.
 *
 * `store` is null only when the server refused the checkout but the
 * subscription read couldn't say which store; then both stores' steps show.
 * `stillOn` = the last check still found the renewal on.
 */
function StoreManagedNotice({
  store,
  rechecking,
  stillOn,
  onRecheck,
}: {
  store: AppStore | null;
  rechecking: boolean;
  stillOn: boolean;
  onRecheck: () => void;
}) {
  const stores: AppStore[] = store ? [store] : ["apple", "google"];
  return (
    <div className="flex flex-col gap-8" data-testid="pay-page">
      <section
        className="flex flex-col items-center gap-4 rounded-2xl border border-border bg-card px-5 py-10 text-center"
        data-testid="pay-store-managed"
        data-store={store ?? "unknown"}
      >
        <Smartphone className="h-8 w-8 text-primary" aria-hidden="true" />
        <h1 className="text-lg font-semibold text-foreground">
          اشتراكك الحالي من{" "}
          {store ? (
            <span dir="ltr">{STORE_NAMES[store]}</span>
          ) : (
            <>
              <span dir="ltr">{STORE_NAMES.apple}</span> أو{" "}
              <span dir="ltr">{STORE_NAMES.google}</span>
            </>
          )}
        </h1>
        <p className="max-w-md text-sm leading-relaxed text-muted-foreground">
          للاشتراك هنا أوقف تجديد اشتراكك في التطبيق أولاً. يبقى اشتراكك الحالي
          فعّالاً حتى نهاية مدته، ثم يبدأ اشتراكك الجديد بعده مباشرة دون أن تدفع
          مرتين.
        </p>
        {stores.map((s) => (
          <div
            key={s}
            className="flex w-full max-w-md flex-col gap-2 rounded-xl bg-surface-2/70 px-4 py-3 text-start"
            data-testid={`pay-store-steps-${s}`}
          >
            {!store && (
              <p className="text-xs font-semibold text-foreground">
                <span dir="ltr">{STORE_NAMES[s]}</span>
              </p>
            )}
            <ol className="flex list-decimal flex-col gap-1 ps-5 text-sm leading-relaxed text-foreground">
              {STORE_RENEWAL_OFF_STEPS[s].map((step) => (
                <li key={step}>{step}</li>
              ))}
            </ol>
          </div>
        ))}
        {stillOn && !rechecking && (
          <p
            className="max-w-md text-xs leading-relaxed text-muted-foreground"
            data-testid="pay-store-still-on"
          >
            ما زال التجديد فعّالاً لدينا. إن أوقفته للتو فانتظر دقيقة ثم حاول
            مجدداً.
          </p>
        )}
        <Button
          onClick={onRecheck}
          disabled={rechecking}
          data-testid="pay-store-recheck"
        >
          {rechecking ? (
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          ) : null}
          أوقفت التجديد — تابع الاشتراك
        </Button>
      </section>
    </div>
  );
}

/**
 * 255: a plan paid here during an app plan already waits to start. One at a
 * time — the server refuses a second (409 `PAYMENT_UPCOMING_PLAN_PENDING`).
 * `upcoming` is null when the refusal came before the read answered.
 */
function UpcomingPlanNotice({ upcoming }: { upcoming: UpcomingPlan | null }) {
  const startsOn = formatStoreSwitchDate(upcoming?.starts_at);
  return (
    <div className="flex flex-col gap-8" data-testid="pay-page">
      <section
        className="flex flex-col items-center gap-3 rounded-2xl border border-border bg-card px-5 py-10 text-center"
        data-testid="pay-upcoming-plan"
      >
        <CalendarClock className="h-8 w-8 text-primary" aria-hidden="true" />
        <h1 className="text-lg font-semibold text-foreground">
          لديك اشتراك يبدأ قريباً
        </h1>
        <p className="max-w-md text-sm leading-relaxed text-muted-foreground">
          {upcoming?.plan_name_ar && startsOn
            ? `اشتراكك في باقة ${upcoming.plan_name_ar}${upcoming.billing_term === "yearly" ? " (سنوي)" : ""} مدفوع، ويبدأ في ${startsOn} عند انتهاء اشتراكك الحالي في التطبيق.`
            : "لديك اشتراك مدفوع يبدأ عند انتهاء اشتراكك الحالي في التطبيق."}
        </p>
        <Link
          href="/chat"
          className="text-sm font-medium text-primary underline-offset-4 hover:underline"
        >
          العودة إلى ريحان
        </Link>
      </section>
    </div>
  );
}
