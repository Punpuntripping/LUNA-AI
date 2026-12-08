"use client";

import Link from "next/link";
import { useAuthStore } from "@/stores/auth-store";
import { buttonVariants } from "@/components/ui/button";
import { loginHref } from "@/lib/safe-next";
import { checkoutPath } from "@/lib/pricing";
import { cn } from "@/lib/utils";
import type { BillingTerm } from "@/types";

interface PlanCheckoutCtaProps {
  /** `plans.plan_id` — the /pay route segment. */
  planId: string;
  /**
   * `yearly` → `/pay/{plan}?term=yearly` (yearly_and_extra_usage.md §4). The
   * query survives the signed-out detour: `safeNext` matches the PATH only and
   * keeps the query string, so signing up resumes the YEARLY checkout.
   */
  term?: BillingTerm;
  highlighted?: boolean;
  label?: string;
  /** Side effect on click (analytics) — navigation is still the link's. */
  onClick?: () => void;
}

/**
 * The «اشترك الآن» CTA on a plan card — a client island inside an otherwise
 * static page, exactly like `HeaderAuthActions`.
 *
 * Two destinations, one button:
 *   - signed in  → `/pay/{plan}` (AuthGuard lets them straight through)
 *   - signed out → `/login?next=%2Fpay%2F{plan}&mode=register`, so signing up
 *     RESUMES the purchase instead of dumping them on /chat. `loginHref` builds
 *     and validates that URL; `/pay` had to be added to the `safeNext`
 *     allowlist for the `next` value to survive.
 *
 * While the session probe is in flight we render the anonymous href rather than
 * a placeholder: /pricing is a public, indexed page whose CTA is the whole
 * point, so it must be a real, crawlable link in the initial HTML. A signed-in
 * user who somehow clicks during the probe lands on /login and is bounced
 * onward by `next` — a slower path, never a wrong one.
 */
export function PlanCheckoutCta({
  planId,
  term = "standard",
  highlighted,
  label = "اشترك الآن",
  onClick,
}: PlanCheckoutCtaProps) {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const isLoading = useAuthStore((s) => s.isLoading);

  const target = checkoutPath(planId, term);
  const href =
    !isLoading && isAuthenticated
      ? target
      : loginHref(target, { register: true });

  return (
    <Link
      href={href}
      className={cn(
        buttonVariants({ variant: highlighted ? "default" : "outline" }),
        "w-full font-semibold",
      )}
      data-testid={
        term === "yearly" ? `pricing-cta-${planId}-yearly` : `pricing-cta-${planId}`
      }
      onClick={onClick}
    >
      {label}
    </Link>
  );
}
