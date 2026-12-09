"use client";

import { useAuthStore } from "@/stores/auth-store";
import { useYearlyPricing } from "@/hooks/use-payments";
import { PlanPrice } from "@/components/pricing/PlanPrice";
import {
  YEARLY_PERIOD,
  YEARLY_UNAVAILABLE_NOTE,
  findPricingPlan,
  resolveYearlyPricing,
} from "@/lib/pricing";
import { cn } from "@/lib/utils";

interface YearlyPlanPricingProps {
  /** `plans.plan_id` of a plan sold yearly (pro / pro_plus / max). */
  planId: string;
  className?: string;
}

/**
 * The price block of a YEARLY card — /pricing and the landing teaser
 * (`.claude/plans/yearly_and_extra_usage.md` §4). A client island inside an
 * otherwise static card, like `PlanCheckoutCta`.
 *
 * Anonymous (and while the session probe is in flight, and when the read
 * fails): the catalog's first-year offer with the list price struck through,
 * «سعر العرض للسنة الأولى، ثم 990.90 ريال سنوياً — يتجدد تلقائياً», and
 * «استرداد كامل خلال 30 يوماً» on a first-year offer card — the same markup the
 * static HTML carries.
 *
 * Signed in: `GET /payments/yearly` re-prices the card with the reader's OWN
 * answer. The offer is once per person per plan, so a used one shows the list
 * price alone, and a reader who already used the one-time 30-day full refund
 * on a new yearly purchase loses the refund line. Every reader shares one
 * query (three cards, one request).
 *
 * Same `PlanPrice` as every other card, so a yearly price cannot render in a
 * different visual language from a monthly one.
 */
export function YearlyPlanPricing({ planId, className }: YearlyPlanPricingProps) {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const isLoading = useAuthStore((s) => s.isLoading);
  const { data: personal } = useYearlyPricing(!isLoading && isAuthenticated);

  const plan = findPricingPlan(planId);
  const view = plan ? resolveYearlyPricing(plan, personal ?? null) : null;
  if (!view) return null;

  return (
    <div className={cn("flex flex-col", className)} data-testid={`yearly-price-${planId}`}>
      <PlanPrice
        price={view.price}
        listPrice={view.listPrice}
        period={YEARLY_PERIOD}
      />
      <p className="mt-2 text-xs text-muted-foreground">
        {view.available ? view.billingNote : YEARLY_UNAVAILABLE_NOTE}
      </p>
      {view.available && view.refundNote && (
        // Same weight as the «المقاعد محدودة» line on a monthly promo card: a
        // property of the offer, not a call to action.
        <p className="mt-1.5 text-xs font-medium text-primary">
          {view.refundNote}
        </p>
      )}
    </div>
  );
}
