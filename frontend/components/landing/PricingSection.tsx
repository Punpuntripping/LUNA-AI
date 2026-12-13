import Link from "next/link";
import { Check, Sparkles } from "lucide-react";
import { cn } from "@/lib/utils";
import { PlanPrice } from "@/components/pricing/PlanPrice";
import { PlanCheckoutCta } from "@/components/pricing/PlanCheckoutCta";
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

/**
 * Pricing teaser on the landing page. Reuses ``PRICING_PLANS`` and the shared
 * ``PlanPrice`` / ``PlanCheckoutCta`` — the same pieces the full /pricing page
 * renders — so the two surfaces cannot drift on a price, a term, or where the
 * CTA leads. That now includes the المشتركون الأوائل resolution: same
 * ``resolvePlanPricing`` call, same fail-safe to list prices.
 *
 * ⚠ ASYNC SERVER COMPONENT. The campaign probe carries a 60-second ISR window,
 * which makes every route rendering this section (``/`` and ``/about_us``, both
 * through ``LandingPageBody``) revalidate on that window instead of being baked
 * once. That is the point — a landing page frozen at a promo price the checkout
 * no longer honours is the §6.1 mismatch, one route further out.
 *
 * The «الدفع غير مُفعّل بعد · الوصول عبر رمز تفعيل» footnote that used to close
 * this section is gone: self-serve checkout went live with the Moyasar Wave 1
 * build, and a landing page that tells a visitor they cannot buy is worse than
 * no footnote at all. Activation codes still work — they are just no longer the
 * only door.
 *
 * «أسبوعي | شهري | سنوي» (yearly_and_extra_usage.md §4): the same toggle and
 * the same rows as /pricing — all three views rendered here, the visible one
 * chosen on the client (`PricingTermProvider`, which also honours `?term=`).
 */
export async function PricingSection() {
  const campaign = await fetchEarlyAdopterCampaign();
  const cards = PRICING_PLANS.map((plan) => ({
    plan,
    pricing: resolvePlanPricing(plan, campaign),
  }));
  // «أسبوعي» = basic, «شهري» = pro / pro_plus / max — same split as /pricing.
  const weeklyCards = cards.filter(({ plan }) => pricingViewOf(plan) === "weekly");
  const monthlyCards = cards.filter(
    ({ plan }) => pricingViewOf(plan) === "standard",
  );
  const promoViews: PricingView[] = [];
  if (weeklyCards.some((card) => card.pricing.isPromo)) promoViews.push("weekly");
  if (monthlyCards.some((card) => card.pricing.isPromo)) promoViews.push("standard");

  return (
    <section id="pricing" className="scroll-mt-20 bg-muted/30 py-16 sm:py-20">
      <div className="mx-auto max-w-6xl px-4">
        <PricingTermProvider>
          {/* Section header */}
          <div className="mx-auto max-w-2xl text-center">
            <span className="text-sm font-semibold text-primary">الباقات والأسعار</span>
            <h2 className="mt-2 text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
              أسعار واضحة، تختار ما يناسبك
            </h2>
            {/* The ONLY scarcity signal permitted anywhere: no remaining count,
                no seat total, no closing date (plan §1.10). Seat-priced views
                only — a yearly purchase never touches a seat. */}
            {promoViews.map((view) => (
              <PricingTermPanel key={view} term={view}>
                <span
                  className="mt-4 inline-flex items-center gap-2 rounded-full border border-primary/30 bg-primary/5 px-4 py-1.5 text-sm font-medium text-primary"
                  data-testid="early-adopter-badge"
                >
                  <Sparkles className="h-4 w-4 shrink-0" />
                  {EARLY_ADOPTER_LABEL} · {SEATS_LIMITED_NOTE}
                </span>
                <PromoTermsLink />
              </PricingTermPanel>
            ))}
            {/* The yearly first-year offer is a promotional price too. */}
            <PricingTermPanel term="yearly">
              <PromoTermsLink />
            </PricingTermPanel>
            <p className="mt-3 text-base leading-relaxed text-muted-foreground">
              تُحتسب النقاط مع كل بحث أو صياغة بحسب حجمه. جميع الأسعار بالريال السعودي.
            </p>
            <PricingTermToggle className="mt-5" />
          </div>

          <PricingTermPanel term="weekly">
            <PlanCards cards={weeklyCards} />
          </PricingTermPanel>
          <PricingTermPanel term="standard">
            <PlanCards cards={monthlyCards} />
          </PricingTermPanel>
          <PricingTermPanel term="yearly">
            <YearlyCards />
          </PricingTermPanel>
        </PricingTermProvider>

        {/* Refund terms stay off the monthly cards (owner, 2026-08-04) — they
            appear only at the refund action in the receipts dialog. The yearly
            cards' 30-day full refund is the plan's §4 exception. */}
        <p className="mt-8 text-center text-sm leading-relaxed text-muted-foreground">
          <Link
            href="/pricing"
            className="font-medium text-primary underline-offset-4 hover:underline"
          >
            تفاصيل الباقات الكاملة
          </Link>
        </p>
        <p className="mt-2 text-center text-xs leading-relaxed text-muted-foreground">
          {PAYMENT_TRUST_NOTE}
        </p>
      </div>
    </section>
  );
}

/** A weekly or monthly row — same row as /pricing (`planRowClass`). */
function PlanCards({
  cards,
}: {
  cards: { plan: PricingPlan; pricing: PlanPricingView }[];
}) {
  return (
    <div className={cn("mt-6", planRowClass(cards.length))}>
      {cards.map(({ plan, pricing }) => (
        <div
          key={plan.id}
          className={cn(
            "relative flex flex-col rounded-2xl border bg-card p-6 lg:p-5 xl:p-6 shadow-sm transition-all duration-200 hover:-translate-y-1 hover:shadow-md",
            plan.highlighted
              ? "border-primary shadow-md ring-1 ring-primary/20"
              : "border-border",
          )}
        >
          {plan.highlighted && (
            <span className="absolute -top-3 right-6 rounded-full bg-primary px-3 py-1 text-xs font-medium text-primary-foreground">
              الأكثر شيوعاً
            </span>
          )}

          <h3 className="text-lg font-bold text-foreground">{plan.nameAr}</h3>
          <p className="mt-1 text-sm text-muted-foreground">{plan.tagline}</p>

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
            // In the card FLOW — the «الأكثر شيوعاً» ribbon already owns the
            // top-right corner.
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
 * «سنوي» — pro / pro_plus / max, the same cards as /pricing's yearly view
 * (price block = the `YearlyPlanPricing` island, extra-usage perk = the last
 * bullet). Three across from lg in a narrower rail.
 */
function YearlyCards() {
  return (
    <div className={cn("mt-6", planRowClass(YEARLY_PRICING_PLANS.length))}>
      {YEARLY_PRICING_PLANS.map((plan) => (
        <div
          key={plan.id}
          className={cn(
            "relative flex flex-col rounded-2xl border bg-card p-6 lg:p-5 xl:p-6 shadow-sm transition-all duration-200 hover:-translate-y-1 hover:shadow-md",
            plan.highlighted
              ? "border-primary shadow-md ring-1 ring-primary/20"
              : "border-border",
          )}
          data-testid={`landing-yearly-card-${plan.id}`}
        >
          {plan.highlighted && (
            <span className="absolute -top-3 right-6 rounded-full bg-primary px-3 py-1 text-xs font-medium text-primary-foreground">
              الأكثر شيوعاً
            </span>
          )}

          <h3 className="text-lg font-bold text-foreground">{plan.nameAr}</h3>
          <p className="mt-1 text-sm text-muted-foreground">{plan.tagline}</p>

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
          </div>
        </div>
      ))}
    </div>
  );
}
