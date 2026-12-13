"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { useYearlyAvailable } from "@/hooks/use-payments";
import { pricingViewFromSearch, type PricingView } from "@/lib/pricing";
import { cn } from "@/lib/utils";

/**
 * «أسبوعي | شهري | سنوي» on /pricing and the landing teaser
 * (`.claude/plans/yearly_and_extra_usage.md` §4; «أسبوعي» = basic, owner
 * 2026-12-13 — basic is a one-time 7-day plan, so it left the monthly row).
 *
 * ⚠ BOTH VIEWS ARE SERVER-RENDERED. /pricing is ISR and the landing page is
 * static-with-revalidate, so neither may read `searchParams` (that would make
 * the route dynamic) and neither may hide its cards behind a client-only
 * render (crawlers would see an empty grid). The server therefore renders the
 * weekly, monthly AND yearly cards into the HTML; these three client pieces
 * only decide which panel is visible:
 *
 *   - `PricingTermProvider` holds the term. It starts on «شهري» (the default,
 *     and what the static HTML shows), then reads `?term=yearly|weekly` from
 *     `window.location` after hydration — the codebase's idiom for a query
 *     param on a static route (see /pay/callback), which keeps the page out of
 *     the useSearchParams Suspense bail-out.
 *   - `PricingTermToggle` is the segmented control. A switch rewrites the URL
 *     in place (`?term=yearly|weekly` added / removed, hash kept) so the view can be
 *     linked and survives a reload — `history.replaceState`, which Next keeps
 *     in sync with its router, and no navigation, so the page never refetches.
 *   - `PricingTermPanel` shows its children only for its own term (`hidden`
 *     otherwise — the markup stays in the document).
 *
 * Public since 2026-12-09 (`YEARLY_PUBLIC` true). With it false (the
 * test-accounts phase) the «سنوي» option and the yearly panel render NOTHING —
 * not even hidden markup — until `useYearlyAvailable()` says the signed-in
 * reader is sold yearly. The toggle itself always renders: «أسبوعي» is the only
 * way to the basic card.
 */

interface PricingTermContextValue {
  term: PricingView;
  setTerm: (term: PricingView) => void;
  /** Yearly is shown to this reader (`useYearlyAvailable`). */
  yearlyAvailable: boolean;
}

const PricingTermContext = createContext<PricingTermContextValue | null>(null);

function usePricingTerm(): PricingTermContextValue {
  const ctx = useContext(PricingTermContext);
  // Outside a provider (never in the app) the page behaves as it did before
  // the toggle existed: monthly, and the toggle does nothing.
  return ctx ?? { term: "standard", setTerm: () => {}, yearlyAvailable: false };
}

export function PricingTermProvider({ children }: { children: ReactNode }) {
  const [term, setTermState] = useState<PricingView>("standard");

  useEffect(() => {
    const fromUrl = pricingViewFromSearch(window.location.search);
    if (fromUrl !== "standard") setTermState(fromUrl);
  }, []);

  const setTerm = useCallback((next: PricingView) => {
    setTermState(next);
    try {
      const url = new URL(window.location.href);
      if (next === "standard") url.searchParams.delete("term");
      else url.searchParams.set("term", next);
      window.history.replaceState(null, "", url.toString());
    } catch {
      // The view still switched; only the shareable URL is lost.
    }
  }, []);

  const yearlyAvailable = useYearlyAvailable();
  // `?term=yearly` for a reader who is not sold yearly reads as monthly.
  const effective: PricingView =
    term === "yearly" && !yearlyAvailable ? "standard" : term;
  const value = useMemo(
    () => ({ term: effective, setTerm, yearlyAvailable }),
    [effective, setTerm, yearlyAvailable],
  );
  return (
    <PricingTermContext.Provider value={value}>
      {children}
    </PricingTermContext.Provider>
  );
}

// DOM order = right to left under dir="rtl": أسبوعي · شهري · سنوي.
const OPTIONS: { value: PricingView; label: string }[] = [
  { value: "weekly", label: "أسبوعي" },
  { value: "standard", label: "شهري" },
  { value: "yearly", label: "سنوي" },
];

/**
 * The segmented control — the same visual as `DetailLevelToggle` (muted track,
 * the active segment raised on `bg-background`), sized to its labels.
 */
export function PricingTermToggle({ className }: { className?: string }) {
  const { term, setTerm, yearlyAvailable } = usePricingTerm();
  const options = yearlyAvailable
    ? OPTIONS
    : OPTIONS.filter((opt) => opt.value !== "yearly");
  return (
    <div
      role="radiogroup"
      aria-label="مدة الاشتراك"
      dir="rtl"
      className={cn(
        "inline-flex h-10 items-center justify-center rounded-md bg-muted p-1 text-muted-foreground",
        className,
      )}
      data-testid="pricing-term-toggle"
    >
      {options.map((opt) => {
        const active = term === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            role="radio"
            aria-checked={active}
            data-state={active ? "active" : "inactive"}
            onClick={() => setTerm(opt.value)}
            className={cn(
              "inline-flex min-w-24 items-center justify-center whitespace-nowrap rounded-sm px-5 py-1.5",
              "text-sm font-medium ring-offset-background transition-all",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
              active
                ? "bg-background text-foreground shadow-sm"
                : "hover:text-foreground",
            )}
            data-testid={`pricing-term-${opt.value}`}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

interface PricingTermPanelProps {
  term: PricingView;
  children: ReactNode;
  className?: string;
}

/**
 * Server-rendered children, shown only while `term` is selected. `hidden`
 * (display:none) rather than unmounting, so both views stay in the HTML and
 * switching never re-mounts the CTA islands inside them.
 */
export function PricingTermPanel({
  term,
  children,
  className,
}: PricingTermPanelProps) {
  const { term: selected, yearlyAvailable } = usePricingTerm();
  // Not sold yearly to this reader: no yearly markup at all (not even hidden).
  if (term === "yearly" && !yearlyAvailable) return null;
  const hidden = selected !== term;
  return (
    <div
      hidden={hidden}
      // The class as well as the attribute: a display utility in `className`
      // (flex, grid) would otherwise beat the UA's `[hidden]` rule.
      className={cn(className, hidden && "hidden")}
      data-testid={`pricing-panel-${term}`}
    >
      {children}
    </div>
  );
}
