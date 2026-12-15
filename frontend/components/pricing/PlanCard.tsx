"use client";

import { Check } from "lucide-react";
import { PlanPrice } from "@/components/pricing/PlanPrice";
import { PlanCheckoutCta } from "@/components/pricing/PlanCheckoutCta";
import { IntroOfferSummary } from "@/components/promo/IntroOfferSummary";
import { INTRO_OFFER_COPY } from "@/components/promo/intro-offer-content";
import { SEATS_LIMITED_NOTE } from "@/lib/pricing";
import type { PlanPricingView, PricingPlan } from "@/lib/pricing";
import type { IntroOffer } from "@/stores/intro-offer-store";

interface PlanCardProps {
  plan: PricingPlan;
  /** `resolvePlanPricing(plan, campaign)` — resolved by the caller, once, so
   *  its campaign badge and this card's price can never disagree. */
  pricing: PlanPricingView;
  /** The profession offer, when it replaces this card's price block. */
  offer?: IntroOffer | null;
  /** «اشترك الآن» for a free user, «ترقية الآن» on a paid plan. */
  ctaLabel: string;
  /** Side effect on the CTA (analytics) — navigation is still the link's. */
  onCtaClick?: () => void;
}

/**
 * One plan card, as the upgrade surfaces draw it: `QuotaUpgradeDialog` (the
 * quota wall, the paid-feature wall, the preview wall) and «ترقية باقتك» in
 * Settings. Lifted out of `QuotaUpgradeDialog` unchanged so the two cannot
 * drift — same structure as app/pricing/page.tsx, tightened one step (p-5,
 * text-base heading) to fit inside a modal.
 *
 * Nothing about a plan is written down here: names, features and prices come
 * from `lib/pricing.ts`, the CTA from `PlanCheckoutCta`, and the offer block
 * from `IntroOfferSummary`.
 */
export function PlanCard({
  plan,
  pricing,
  offer = null,
  ctaLabel,
  onCtaClick,
}: PlanCardProps) {
  return (
    <div
      className={`relative flex flex-col rounded-2xl border bg-card p-5 ${
        plan.highlighted || offer ? "border-primary shadow-lg" : "border-border"
      }`}
      data-testid={offer ? "intro-offer-card" : `plan-card-${plan.id}`}
    >
      {(offer || plan.highlighted) && (
        <span className="absolute -top-3 right-5 rounded-full bg-primary px-3 py-1 text-xs font-medium text-primary-foreground">
          {offer
            ? INTRO_OFFER_COPY.headline(offer.profession_group)
            : "الأكثر شيوعاً"}
        </span>
      )}

      <h3 className="text-base font-bold text-foreground">{plan.nameAr}</h3>
      <p className="mt-1 text-xs text-muted-foreground">{plan.tagline}</p>

      {offer ? (
        // The offer's own block carries the schedule (price and months from
        // the server), the non-refundable first payment, the cancel line,
        // «المقاعد محدودة» and the promo-terms link.
        <IntroOfferSummary offer={offer} className="mt-4" />
      ) : (
        <>
          <PlanPrice
            price={pricing.price}
            listPrice={pricing.listPrice}
            period={plan.period}
            className="mt-4"
          />
          <p className="mt-2 text-xs text-muted-foreground">
            {pricing.billingNote}
          </p>
          {pricing.isPromo && (
            <p className="mt-1.5 text-xs font-medium text-primary">
              {SEATS_LIMITED_NOTE}
            </p>
          )}
        </>
      )}

      <ul className="mt-5 flex flex-col gap-2.5">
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

      <div className="mt-auto pt-6">
        <PlanCheckoutCta
          planId={plan.id}
          highlighted={plan.highlighted || offer !== null}
          label={ctaLabel}
          onClick={onCtaClick}
        />
      </div>
    </div>
  );
}
