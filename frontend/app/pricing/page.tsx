import type { Metadata } from "next";
import { Check, ShieldCheck, Sparkles } from "lucide-react";
import { SitePageShell } from "@/components/site/SitePageShell";
import { PlanPrice } from "@/components/pricing/PlanPrice";
import { PlanCheckoutCta } from "@/components/pricing/PlanCheckoutCta";
import { TamaraBadgeLine } from "@/components/pricing/TamaraBadgeLine";
import { PromoTermsLink } from "@/components/pricing/PromoTermsLink";
import {
  PricingTermPanel,
  PricingTermProvider,
  PricingTermToggle,
} from "@/components/pricing/PricingTerm";
import { YearlyPlanPricing } from "@/components/pricing/YearlyPlanPricing";
import { planRowClass } from "@/components/pricing/plan-row";
import {
  EARLY_ADOPTER_LABEL,
  PAYMENT_TRUST_NOTE,
  PRICING_PLANS,
  SEATS_LIMITED_NOTE,
  YEARLY_PRICING_PLANS,
  fetchEarlyAdopterCampaign,
  pricingViewOf,
  resolvePlanPricing,
  yearlyExtraUsageFeature,
  type PlanPricingView,
  type PricingPlan,
  type PricingView,
} from "@/lib/pricing";

export const metadata: Metadata = {
  title: "الباقات والأسعار — ريحان",
  description:
    "باقات اشتراك ريحان: الأساسية والاحترافية والاحترافية بلس والقصوى.",
  alternates: {
    canonical: "/pricing",
  },
};

/**
 * ISR, one minute (.claude/plans/early_adopters.md §6.1).
 *
 * This page was statically rendered — baked once, served forever — which was
 * fine while the prices were constants. With a campaign that opens and closes by
 * a one-row UPDATE, a frozen card showing 39.90 against a checkout charging
 * 49.90 is the worst mismatch available: it is discovered at the moment of
 * payment. Sixty seconds bounds that window, and the runbook still purges this
 * path explicitly when the campaign closes (percent-encoded, or the 200 lies).
 *
 * Seat batches (pricing_campaigns_v2) make this load-bearing rather than
 * cautious: when a batch fills, the next opens with no deploy and possibly a
 * different promo price and month count, so the card's price AND its «لأول …»
 * note both come from the campaign payload and must refresh within the window.
 * Never raise this number.
 *
 * «أسبوعي | شهري | سنوي» (yearly_and_extra_usage.md §4) does NOT change this:
 * all three views are rendered here, anonymously, and `?term=` is read on the
 * client (`PricingTermProvider`). Reading `searchParams` in this component
 * would make the page dynamic and drop the ISR window above.
 *
 * ⚠ Must stay a literal — Next only accepts a statically analysable value here,
 * so `EARLY_ADOPTER_REVALIDATE_SECONDS` cannot be imported into this position.
 * The two are kept equal by hand.
 */
export const revalidate = 60;

// Next.js App Router requires a default export for page files.
// eslint-disable-next-line import/no-default-export
export default async function PricingPage() {
  // Fails safe to "closed" ⇒ list prices, on a timeout, a 404, an unreachable
  // backend (which is what `npm run build` sees) or a malformed body.
  const campaign = await fetchEarlyAdopterCampaign();
  const cards = PRICING_PLANS.map((plan) => ({
    plan,
    pricing: resolvePlanPricing(plan, campaign),
  }));
  // «أسبوعي» = basic (a one-time week), «شهري» = pro / pro_plus / max.
  const weeklyCards = cards.filter(({ plan }) => pricingViewOf(plan) === "weekly");
  const monthlyCards = cards.filter(
    ({ plan }) => pricingViewOf(plan) === "standard",
  );
  // Announce the campaign only when a card IN THAT VIEW is genuinely
  // discounted — an open flag whose payload priced nothing must not put a
  // badge over list prices.
  const promoViews: PricingView[] = [];
  if (weeklyCards.some((card) => card.pricing.isPromo)) promoViews.push("weekly");
  if (monthlyCards.some((card) => card.pricing.isPromo)) promoViews.push("standard");

  return (
    <SitePageShell>
      {/* max-w-6xl, not 5xl: four cards across at xl need ~260px each. */}
      <main className="mx-auto max-w-6xl px-4 py-12">
        <PricingTermProvider>
          {/* Page title */}
          <header className="mb-10 flex flex-col items-center gap-4 text-center">
            <h1 className="text-3xl font-bold tracking-tight text-foreground">
              الباقات والأسعار
            </h1>
            {/* The ONLY scarcity signal permitted anywhere: no remaining count,
                no seat total, no closing date (plan §1.10). It belongs to the
                seat-priced views (weekly / monthly) — a yearly purchase never
                touches a seat — and only to a view with a discounted card. */}
            {promoViews.map((view) => (
              <PricingTermPanel
                key={view}
                term={view}
                className="flex flex-col items-center gap-4"
              >
                <span
                  className="inline-flex items-center gap-2 rounded-full border border-primary/30 bg-primary/5 px-4 py-1.5 text-sm font-medium text-primary"
                  data-testid="early-adopter-badge"
                >
                  <Sparkles className="h-4 w-4 shrink-0" />
                  {EARLY_ADOPTER_LABEL} · {SEATS_LIMITED_NOTE}
                </span>
                <PromoTermsLink />
              </PricingTermPanel>
            ))}
            {/* The yearly first-year offer is a promotional price too, so its
                conditions travel with it (PromoTermsLink's rule). */}
            <PricingTermPanel term="yearly">
              <PromoTermsLink />
            </PricingTermPanel>
            <p className="max-w-xl text-sm leading-relaxed text-muted-foreground">
              اختر الباقة الأنسب لك.
            </p>
            <PricingTermToggle />
          </header>

          <PricingTermPanel term="weekly">
            <PlanCards cards={weeklyCards} />
          </PricingTermPanel>
          <PricingTermPanel term="standard">
            <PlanCards cards={monthlyCards} />
          </PricingTermPanel>
          <PricingTermPanel term="yearly">
            <YearlyCards />
          </PricingTermPanel>

          {/* Refund terms stay off the MONTHLY cards (owner, 2026-08-04) — they
              surface only at the refund action, in the receipts dialog, where
              they can't be misread as an anytime-refund promise. The yearly
              first-year OFFER card's «استرداد كامل خلال 30 يوماً» is the one
              exception (yearly plan §4; offer-only since 2026-12-09). */}
          <div className="mx-auto mt-8 flex max-w-2xl flex-col items-center gap-2 text-center">
            <p className="flex items-start gap-2 text-xs leading-relaxed text-muted-foreground">
              <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
              <span>{PAYMENT_TRUST_NOTE}</span>
            </p>
          </div>

          <p className="mt-6 text-center text-xs leading-relaxed text-muted-foreground">
            تُستهلك النقاط مع كل بحث أو صياغة بحسب حجمها. جميع الأسعار بالريال
            السعودي.
          </p>
        </PricingTermProvider>
      </main>
    </SitePageShell>
  );
}

/**
 * A weekly or monthly row — the card unchanged from before the toggle; the
 * row's shape follows the card count (`planRowClass`).
 */
function PlanCards({
  cards,
}: {
  cards: { plan: PricingPlan; pricing: PlanPricingView }[];
}) {
  return (
    <div className={planRowClass(cards.length)}>
      {cards.map(({ plan, pricing }) => (
        <div
          key={plan.id}
          className={`relative flex flex-col rounded-2xl border bg-card p-6 lg:p-5 xl:p-6 ${
            plan.highlighted
              ? "border-primary shadow-lg"
              : "border-border"
          }`}
        >
          {plan.highlighted && (
            <span className="absolute -top-3 right-6 rounded-full bg-primary px-3 py-1 text-xs font-medium text-primary-foreground">
              الأكثر شيوعاً
            </span>
          )}

          <h2 className="text-lg font-bold text-foreground">
            {plan.nameAr}
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {plan.tagline}
          </p>

          <PlanPrice
            price={pricing.price}
            listPrice={pricing.listPrice}
            period={plan.period}
            className="mt-5"
          />
          <p className="mt-2 text-xs text-muted-foreground">
            {pricing.billingNote}
          </p>
          {pricing.isPromo && (
            // In the card FLOW, not absolutely positioned: the «الأكثر
            // شيوعاً» ribbon already owns the top-right corner.
            <p className="mt-1.5 text-xs font-medium text-primary">
              {SEATS_LIMITED_NOTE}
            </p>
          )}

          <ul className="mt-6 flex flex-col gap-3">
            {plan.features.map((feature) => (
              <li
                key={feature}
                className="flex items-start gap-2 text-sm text-foreground"
              >
                <Check className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                <span>{feature}</span>
              </li>
            ))}
          </ul>

          <div className="mt-auto pt-7">
            <PlanCheckoutCta
              planId={plan.id}
              highlighted={plan.highlighted}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * «سنوي» (yearly_and_extra_usage.md §4) — pro / pro_plus / max only; basic is a
 * one-time week and is never sold yearly. Same card, same `PlanPrice`; the
 * price block is a client island that re-prices for a signed-in reader (a used
 * first-year offer shows the list price), and the extra-usage perk is the last
 * bullet. Three across from lg in a narrower rail, so each card keeps the
 * monthly cards' width.
 */
function YearlyCards() {
  return (
    <div className={planRowClass(YEARLY_PRICING_PLANS.length)}>
      {YEARLY_PRICING_PLANS.map((plan) => (
        <div
          key={plan.id}
          className={`relative flex flex-col rounded-2xl border bg-card p-6 lg:p-5 xl:p-6 ${
            plan.highlighted
              ? "border-primary shadow-lg"
              : "border-border"
          }`}
          data-testid={`pricing-yearly-card-${plan.id}`}
        >
          {plan.highlighted && (
            <span className="absolute -top-3 right-6 rounded-full bg-primary px-3 py-1 text-xs font-medium text-primary-foreground">
              الأكثر شيوعاً
            </span>
          )}

          <h2 className="text-lg font-bold text-foreground">
            {plan.nameAr}
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {plan.tagline}
          </p>

          <YearlyPlanPricing planId={plan.id} className="mt-5" />

          <ul className="mt-6 flex flex-col gap-3">
            {[
              ...plan.features,
              yearlyExtraUsageFeature(plan.yearly.extraPoints),
            ].map((feature) => (
              <li
                key={feature}
                className="flex items-start gap-2 text-sm text-foreground"
              >
                <Check className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                <span>{feature}</span>
              </li>
            ))}
          </ul>

          <div className="mt-auto pt-7">
            <PlanCheckoutCta
              planId={plan.id}
              term="yearly"
              highlighted={plan.highlighted}
            />
            {/* Tamara — a way to pay for a YEARLY plan, under the button,
                small (owner 2026-12-17). Yearly cards only: Tamara is never
                sold monthly or weekly. */}
            <TamaraBadgeLine size="sm" className="mt-3 justify-center" />
          </div>
        </div>
      ))}
    </div>
  );
}
