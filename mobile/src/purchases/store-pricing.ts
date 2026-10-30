import { AR_NUM_LOCALE, toLatinDigits, type AppStore, type AppStoreOffer } from "@contracts";

import { formatCount, type ArabicPlural } from "@/lib/format";

import type {
  StoreDiscountPhaseShape,
  StoreDiscountShape,
  StorePricingPhaseShape,
  StoreProductShape,
  StoreSubscriptionOptionShape,
} from "./store-shapes";

// Store product → the prices the paywall shows (plan 08 §4.1 P3), pure. Every
// amount comes from the store: Apple's intro price / promotional discount /
// product price, Google's offer pricing phase / base plan price. Never a
// constant. Amounts are formatted here (Latin digits, the currency's own
// decimals) instead of using the store's `priceString`, which follows the
// device locale and can carry Arabic-Indic digits (numerals policy).

// -----------------------------------------------
// Money
// -----------------------------------------------

export interface Money {
  amount: number;
  /** ISO 4217, as the store reports it (the user's storefront currency). */
  currency: string;
}

/** The currency's minor-unit digits (SAR 2, KWD 3, JPY 0); 2 when unknown. */
function fractionDigits(currency: string): number {
  try {
    const digits = new Intl.NumberFormat(AR_NUM_LOCALE, { style: "currency", currency }).resolvedOptions()
      .maximumFractionDigits;
    return typeof digits === "number" && digits >= 0 && digits <= 3 ? digits : 2;
  } catch {
    return 2;
  }
}

/**
 * «1,234.50» — Latin digits, `.` decimal, `,` grouping, the currency's decimals
 * (the web's `formatSar` shape). Built on `toFixed`, which is locale-free: a
 * device ICU that ignores `-u-nu-latn` would otherwise give «94٫90» on a price.
 */
export function formatAmount(money: Money): string {
  const fixed = toLatinDigits(Math.abs(money.amount).toFixed(fractionDigits(money.currency)));
  const [whole, fraction] = fixed.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${money.amount < 0 ? "-" : ""}${grouped}${fraction ? `.${fraction}` : ""}`;
}

/** «ريال» for SAR (the web's wording, «49.90 ريال»); the ISO code otherwise. */
export function currencyLabel(currency: string): string {
  const code = currency.trim().toUpperCase();
  return code === "SAR" ? "ريال" : code;
}

/** «94.90 ريال». */
export function formatMoney(money: Money): string {
  return `${formatAmount(money)} ${currencyLabel(money.currency)}`;
}

function sameCurrency(a: Money, b: Money): boolean {
  return a.currency.trim().toUpperCase() === b.currency.trim().toUpperCase();
}

function moneyOfPhase(phase: StorePricingPhaseShape): Money {
  return { amount: phase.price.amountMicros / 1_000_000, currency: phase.price.currencyCode };
}

// -----------------------------------------------
// Periods
// -----------------------------------------------

export type PeriodUnit = "day" | "week" | "month" | "year";

export interface Period {
  unit: PeriodUnit;
  count: number;
}

const UNIT_BY_LETTER: Readonly<Record<string, PeriodUnit>> = { D: "day", W: "week", M: "month", Y: "year" };
const UNIT_BY_NAME: Readonly<Record<string, PeriodUnit>> = { DAY: "day", WEEK: "week", MONTH: "month", YEAR: "year" };

/** `P1M` → one month. Anything else (null, `P1M2D`, `P0M`) → null. */
export function parseIsoPeriod(iso: string | null | undefined): Period | null {
  const m = /^P(\d+)([DWMY])$/i.exec((iso ?? "").trim());
  if (!m) return null;
  const count = Number(m[1]);
  return count > 0 ? { unit: UNIT_BY_LETTER[m[2].toUpperCase()], count } : null;
}

/** SDK unit name + count (`MONTH`, 1) → a period, or null. */
export function periodOf(unit: string, count: number): Period | null {
  const u = UNIT_BY_NAME[unit.trim().toUpperCase()];
  return u && Number.isInteger(count) && count > 0 ? { unit: u, count } : null;
}

/** Whole months covered by `cycles` × `period`; null when not month-based. */
export function monthsOf(period: Period, cycles: number): number | null {
  if (!Number.isInteger(cycles) || cycles < 1) return null;
  if (period.unit === "month") return period.count * cycles;
  if (period.unit === "year") return 12 * period.count * cycles;
  return null;
}

function samePeriod(a: Period | null, b: Period | null): boolean {
  return a !== null && b !== null && a.unit === b.unit && a.count === b.count;
}

/** How many renewal periods one charge covers (2 for a 2-month up-front charge
 *  on a monthly plan); 1 when the two cannot be compared. */
function spanRatio(charge: Period | null, base: Period | null): number {
  if (!charge || !base) return 1;
  if (charge.unit === base.unit) return charge.count / base.count;
  const chargeMonths = monthsOf(charge, 1);
  const baseMonths = monthsOf(base, 1);
  return chargeMonths !== null && baseMonths !== null ? chargeMonths / baseMonths : 1;
}

const EVERY_FORMS: Readonly<Record<PeriodUnit, ArabicPlural>> = {
  day: { one: "يوم", two: "يومين", few: "أيام", many: "يوماً" },
  week: { one: "أسبوع", two: "أسبوعين", few: "أسابيع", many: "أسبوعاً" },
  month: { one: "شهر", two: "شهرين", few: "أشهر", many: "شهراً" },
  year: { one: "سنة", two: "سنتين", few: "سنوات", many: "سنة" },
};

const LENGTH_FORMS: Readonly<Record<PeriodUnit, ArabicPlural>> = {
  day: { one: "يوم واحد", two: "يومان", few: "أيام", many: "يوماً" },
  week: { one: "أسبوع واحد", two: "أسبوعان", few: "أسابيع", many: "أسبوعاً" },
  month: { one: "شهر واحد", two: "شهران", few: "أشهر", many: "شهراً" },
  year: { one: "سنة واحدة", two: "سنتان", few: "سنوات", many: "سنة" },
};

const ADVERBS: Readonly<Record<PeriodUnit, string>> = {
  day: "يومياً",
  week: "أسبوعياً",
  month: "شهرياً",
  year: "سنوياً",
};

/** «كل شهر» · «كل شهرين» · «كل 3 أشهر» — the renewal cadence. */
export function everyPhrase(period: Period): string {
  return `كل ${formatCount(period.count, EVERY_FORMS[period.unit])}`;
}

/** «شهر واحد» · «شهران» · «3 أشهر» — a subscription's length. */
export function lengthPhrase(period: Period): string {
  return formatCount(period.count, LENGTH_FORMS[period.unit]);
}

/** «شهرياً» beside a price (the web's `period` label); «كل 3 أشهر» for longer periods. */
export function cadenceLabel(period: Period): string {
  return period.count === 1 ? ADVERBS[period.unit] : everyPhrase(period);
}

// -----------------------------------------------
// Offer → store objects
// -----------------------------------------------

/** Google base plan of `sub:basePlan` (`pro:monthly` → `monthly`); `monthly` when absent. */
export function googleBasePlanId(productId: string): string {
  const at = productId.indexOf(":");
  const base = at >= 0 ? productId.slice(at + 1).trim() : "";
  return base || "monthly";
}

/** Google subscription id of `sub:basePlan` (`pro:monthly` → `pro`). */
export function googleSubscriptionId(productId: string): string {
  const at = productId.indexOf(":");
  return at >= 0 ? productId.slice(0, at) : productId;
}

/** The Google option the app buys (research §C1): `monthly:<offer_ref>` for a
 *  developer offer, the base plan `monthly` for regular; null otherwise. */
export function googleOptionId(offer: AppStoreOffer): string | null {
  const base = googleBasePlanId(offer.product_id);
  if (offer.purchase === "regular") return base;
  if (offer.purchase === "developer_offer" && offer.offer_ref) return `${base}:${offer.offer_ref}`;
  return null;
}

export function findGoogleOption(
  product: StoreProductShape,
  optionId: string,
): StoreSubscriptionOptionShape | null {
  return product.subscriptionOptions?.find((o) => o.id === optionId) ?? null;
}

/** Apple promotional offer whose identifier (the Promotional Offer Product
 *  Code, NOT the reference name — research §B1) equals `offerRef`. */
export function findAppleDiscount(product: StoreProductShape, offerRef: string | null): StoreDiscountShape | null {
  if (!offerRef) return null;
  return product.discounts?.find((d) => d.identifier === offerRef) ?? null;
}

/** A Google product with no subscription options: a one-time product (Basic)
 *  or a RevenueCat Test Store product. One price, no offer to auto-pick. */
export function hasNoGoogleOptions(product: StoreProductShape): boolean {
  return !product.subscriptionOptions || product.subscriptionOptions.length === 0;
}

// -----------------------------------------------
// Offer → prices
// -----------------------------------------------

export type StorePricing =
  | { kind: "missing" }
  | {
      kind: "priced";
      /** What the store charges now (the most prominent price). */
      billed: Money;
      /** The renewal / list price after any offer. */
      regular: Money;
      /** The regular price of the span one `billed` charge covers — the
       *  struck-through figure (= `regular` unless an offer is paid up front). */
      regularForCharge: Money;
      /** `billed` is strictly below `regularForCharge` (else no strike-through, like the web). */
      discounted: boolean;
      /** Discounted months (store first, `offer_months` as fallback); null when not discounted. */
      offerMonths: number | null;
      /** Period one `billed` charge covers. */
      billedPeriod: Period | null;
      /** Renewal period of the plan (null for one-time products). */
      basePeriod: Period | null;
    };

const MISSING: StorePricing = { kind: "missing" };

function priced(
  billed: Money,
  regular: Money,
  offerMonths: number | null,
  billedPeriod: Period | null,
  basePeriod: Period | null,
): StorePricing {
  const regularForCharge: Money = {
    amount: regular.amount * spanRatio(billedPeriod, basePeriod),
    currency: regular.currency,
  };
  const discounted = sameCurrency(billed, regular) && billed.amount < regularForCharge.amount;
  return {
    kind: "priced",
    billed,
    regular,
    regularForCharge: discounted ? regularForCharge : regular,
    discounted,
    offerMonths: discounted ? offerMonths : null,
    billedPeriod: discounted ? billedPeriod : basePeriod,
    basePeriod,
  };
}

function applePhasePricing(
  phase: StoreDiscountPhaseShape,
  regular: Money,
  basePeriod: Period | null,
  offer: AppStoreOffer,
): StorePricing {
  const chargePeriod = periodOf(phase.periodUnit, phase.periodNumberOfUnits);
  const storeMonths = chargePeriod ? monthsOf(chargePeriod, phase.cycles) : null;
  return priced(
    { amount: phase.price, currency: regular.currency },
    regular,
    storeMonths ?? offer.offer_months,
    chargePeriod,
    basePeriod,
  );
}

function applePricing(offer: AppStoreOffer, product: StoreProductShape): StorePricing {
  const regular: Money = { amount: product.price, currency: product.currencyCode };
  const basePeriod = parseIsoPeriod(product.subscriptionPeriod);
  switch (offer.purchase) {
    case "regular":
      return priced(regular, regular, null, basePeriod, basePeriod);
    case "intro":
      // No intro configured on the product: Apple charges the regular price, so that is what shows.
      return product.introPrice
        ? applePhasePricing(product.introPrice, regular, basePeriod, offer)
        : priced(regular, regular, null, basePeriod, basePeriod);
    case "promotional": {
      const discount = findAppleDiscount(product, offer.offer_ref);
      return discount ? applePhasePricing(discount, regular, basePeriod, offer) : MISSING;
    }
    default:
      return MISSING;
  }
}

function googlePricing(offer: AppStoreOffer, product: StoreProductShape): StorePricing {
  if (hasNoGoogleOptions(product)) {
    if (offer.purchase !== "regular") return MISSING;
    const only: Money = { amount: product.price, currency: product.currencyCode };
    const period = parseIsoPeriod(product.subscriptionPeriod);
    return priced(only, only, null, period, period);
  }
  // `product.price` is the DEFAULT option's price, which may be an offer:
  // the regular price is always the base plan's full-price phase.
  const base = findGoogleOption(product, googleBasePlanId(offer.product_id));
  const baseFull = base?.fullPricePhase ?? null;
  if (!baseFull) return MISSING;
  const basePeriod = periodOf(baseFull.billingPeriod.unit, baseFull.billingPeriod.value);
  if (offer.purchase === "regular") {
    const regular = moneyOfPhase(baseFull);
    return priced(regular, regular, null, basePeriod, basePeriod);
  }
  const optionId = googleOptionId(offer);
  const option = optionId ? findGoogleOption(product, optionId) : null;
  if (!option) return MISSING;
  const regular = moneyOfPhase(option.fullPricePhase ?? baseFull);
  const first = option.pricingPhases[0];
  if (!first || option.pricingPhases.length < 2) return priced(regular, regular, null, basePeriod, basePeriod);
  const chargePeriod = periodOf(first.billingPeriod.unit, first.billingPeriod.value);
  const storeMonths = chargePeriod ? monthsOf(chargePeriod, first.billingCycleCount ?? 1) : null;
  return priced(moneyOfPhase(first), regular, storeMonths ?? offer.offer_months, chargePeriod, basePeriod);
}

/** What the store will charge for `offer` on `product`. `missing` = the offer
 *  the backend chose is not on the store product (a rolled-over batch, a
 *  misconfigured product): never fall back to another price silently. */
export function resolveStorePricing(store: AppStore, offer: AppStoreOffer, product: StoreProductShape): StorePricing {
  return store === "apple" ? applePricing(offer, product) : googlePricing(offer, product);
}

/** Whether a charge period equals the renewal period (pay as you go). */
export function chargesPerPeriod(pricing: Extract<StorePricing, { kind: "priced" }>): boolean {
  return samePeriod(pricing.billedPeriod, pricing.basePeriod);
}
