import type { AppOffersResponse, AppStore, AppStoreOffer, ManagedBy } from "@contracts";

import { managedByStoreLine, offerSpan, PAYWALL_COPY, PLAN_COPY, PLAN_ORDER, type PlanCopy, type PlanId } from "./catalog";
import {
  cadenceLabel,
  chargesPerPeriod,
  currencyLabel,
  everyPhrase,
  formatAmount,
  formatMoney,
  lengthPhrase,
  resolveStorePricing,
  type Money,
  type Period,
  type StorePricing,
} from "./store-pricing";
import type { StoreProductShape } from "./store-shapes";

// `GET /payments/app-offers` + the store products → what the paywall draws
// (plan 08 §4.1 P3), pure. The backend decides WHO gets WHICH offer; the store
// decides what it costs. Apple 3.1.2: the billed amount is the biggest figure,
// the full renewal price is stated clearly, with the term and the auto-renew line.

export type CardStatus = "buy" | "current" | "unavailable";

export interface CardPrice {
  /** The amount billed now — the card's most prominent figure. */
  amount: string;
  /** «ريال», or the ISO code of another storefront currency. */
  currency: string;
  /** The regular amount, struck through — only while an offer is cheaper. */
  regularAmount: string | null;
  /** «شهرياً» · «لأول شهرين» (one up-front charge) · «لمدة 7 أيام». */
  cadence: string;
}

export interface PlanCard {
  planId: PlanId;
  copy: PlanCopy;
  /** `buy` (CTA) · `current` («باقتك الحالية», nothing to buy) · `unavailable` (store lacks the offer). */
  status: CardStatus;
  offer: AppStoreOffer | null;
  price: CardPrice | null;
  /** The muted line under the price (term, offer span, Basic's «بدون تجديد تلقائي»). */
  billingNote: string | null;
  /** «المقاعد محدودة» — only if the backend says so (never since plan 08 O7: app offers are uncapped). */
  limitedSeats: boolean;
  /** «59.90 ريال لأول شهرين، ثم 94.90 ريال شهرياً» while discounted. */
  schedule: string | null;
  /** The auto-renew disclosure (pro / pro_plus / max). */
  renewal: string | null;
  /** Why an `unavailable` card cannot be bought. */
  unavailableNote: string | null;
  /** ISO currency of the price, for the «بالريال السعودي» footer. */
  currencyCode: string | null;
}

export interface PaywallModel {
  state: "ready" | "disabled";
  /** Disabled / nothing to show, in Arabic. */
  message: string | null;
  /** «اشتراكك مُدار من موقع ريحان» (no link, O5) · «اشتراكك يُدار من Google Play». */
  managedNotice: string | null;
  /** Buying now ends a running web plan → confirm first. */
  endsWebPlan: boolean;
  cards: PlanCard[];
  /** «المشتركون الأوائل · المقاعد محدودة» + the promo-terms link (web /pricing header). */
  campaignVisible: boolean;
  /** Every shown price is in SAR → «جميع الأسعار بالريال السعودي». */
  allSar: boolean;
}

export interface PaywallInput {
  /** The device's store. */
  store: AppStore;
  response: AppOffersResponse;
  /** Store products by identifier (Apple product id, Google `sub:basePlan`, one-time id). */
  products: ReadonlyMap<string, StoreProductShape>;
}

/** SDK missing, no key, or the backend kill switch: nothing is sold. */
export const DISABLED_PAYWALL: PaywallModel = Object.freeze({
  state: "disabled",
  message: PAYWALL_COPY.disabled,
  managedNotice: null,
  endsWebPlan: false,
  cards: [],
  campaignVisible: false,
  allSar: true,
}) as PaywallModel;

function managedNotice(managedBy: ManagedBy | undefined, store: AppStore): string | null {
  if (managedBy === "moyasar") return PAYWALL_COPY.managedByWeb;
  if ((managedBy === "apple" || managedBy === "google") && managedBy !== store) return managedByStoreLine(managedBy);
  return null;
}

function renewalLine(store: AppStore, regular: Money, basePeriod: Period | null): string {
  const every = basePeriod ? everyPhrase(basePeriod) : "عند نهاية كل فترة";
  const price = formatMoney(regular);
  return store === "apple"
    ? `يتجدد الاشتراك تلقائياً ${every} بسعر ${price} ما لم تُلغِه قبل 24 ساعة على الأقل من نهاية الفترة الحالية. ` +
        "يُخصم المبلغ من حسابك في App Store عند تأكيد الشراء، ويمكنك إدارة الاشتراك أو إلغاؤه من إعدادات حسابك في App Store."
    : `يتجدد الاشتراك تلقائياً ${every} بسعر ${price} ما لم تُلغِه قبل نهاية الفترة الحالية. ` +
        "يُخصم المبلغ من حسابك في Google Play عند تأكيد الشراء، ويمكنك إدارة الاشتراك أو إلغاؤه من اشتراكات Google Play.";
}

function emptyCard(copy: PlanCopy, status: CardStatus, offer: AppStoreOffer | null, note: string | null): PlanCard {
  return {
    planId: copy.id,
    copy,
    status,
    offer,
    price: null,
    billingNote: null,
    limitedSeats: false,
    schedule: null,
    renewal: null,
    unavailableNote: note,
    currencyCode: null,
  };
}

function pricedCard(
  store: AppStore,
  copy: PlanCopy,
  offer: AppStoreOffer,
  pricing: Extract<StorePricing, { kind: "priced" }>,
): PlanCard {
  const { billed, regular, regularForCharge, discounted, offerMonths, basePeriod } = pricing;
  const span = offerMonths !== null ? offerSpan(offerMonths) : "لمدة محددة";

  let cadence: string;
  if (!copy.renews) cadence = PAYWALL_COPY.basicCadence;
  else if (discounted && !chargesPerPeriod(pricing) && offerMonths !== null) cadence = offerSpan(offerMonths);
  else cadence = basePeriod ? cadenceLabel(basePeriod) : "شهرياً";

  let billingNote: string;
  if (!copy.renews) billingNote = PAYWALL_COPY.basicNote;
  else {
    const term = basePeriod ? `فترة الاشتراك ${lengthPhrase(basePeriod)}` : PAYWALL_COPY.termFallback;
    billingNote = discounted ? `${term} · سعر العرض ${span}، ثم يعود إلى السعر المعتاد` : term;
  }

  const renewalCadence = basePeriod ? cadenceLabel(basePeriod) : "شهرياً";
  return {
    planId: copy.id,
    copy,
    status: "buy",
    offer,
    price: {
      amount: formatAmount(billed),
      currency: currencyLabel(billed.currency),
      regularAmount: discounted ? formatAmount(regularForCharge) : null,
      cadence,
    },
    billingNote,
    limitedSeats: discounted && offer.limited_seats,
    schedule:
      discounted && copy.renews ? `${formatMoney(billed)} ${span}، ثم ${formatMoney(regular)} ${renewalCadence}` : null,
    renewal: copy.renews ? renewalLine(store, regular, basePeriod) : null,
    unavailableNote: null,
    currencyCode: billed.currency.trim().toUpperCase(),
  };
}

function buildCard(planId: PlanId, input: PaywallInput): PlanCard | null {
  const { response, products, store } = input;
  const copy = PLAN_COPY[planId];
  // `pro_plus` is absent from a backend older than plan 08 O7 → no card.
  const offer = response[planId] ?? null;
  // Nothing to buy: the running plan keeps its card («باقتك الحالية»), a plan
  // below it (or one the other store bills) is left out.
  if (!offer) return response.current_plan === planId ? emptyCard(copy, "current", null, null) : null;
  const product = products.get(offer.product_id);
  if (!product) return emptyCard(copy, "unavailable", offer, PAYWALL_COPY.productUnavailable);
  const pricing = resolveStorePricing(store, offer, product);
  if (pricing.kind === "missing") return emptyCard(copy, "unavailable", offer, PAYWALL_COPY.offerUnavailable);
  return pricedCard(store, copy, offer, pricing);
}

export function buildPaywallModel(input: PaywallInput): PaywallModel {
  const { response, store } = input;
  if (response.enabled !== true) return DISABLED_PAYWALL;
  const cards = PLAN_ORDER.map((id) => buildCard(id, input)).filter((c): c is PlanCard => c !== null);
  const notice = managedNotice(response.managed_by, store);
  return {
    state: "ready",
    message: cards.length === 0 && !notice ? PAYWALL_COPY.noPlans : null,
    managedNotice: notice,
    // Only a subscription (Pro / Pro Plus / Max) store purchase replaces the web plan
    // (and refunds its unused value — backend B5); a Basic purchase stacks, so it
    // never triggers the notice.
    endsWebPlan: response.ends_web_plan === true && cards.some((c) => c.status === "buy" && endsWebPlanFor(c.planId)),
    cards,
    campaignVisible: cards.some((c) => c.limitedSeats),
    allSar: cards.every((c) => c.currencyCode === null || c.currencyCode === "SAR"),
  };
}

/** Product ids the device reports intro-eligible (`INTRO_ELIGIBILITY_STATUS_ELIGIBLE`
 *  only — RevenueCat: on UNKNOWN show the non-intro price). */
export function introEligibleIds(
  result: Readonly<Record<string, { status: number }>>,
  eligibleStatus: number,
): string[] {
  return Object.entries(result)
    .filter(([, e]) => e.status === eligibleStatus)
    .map(([id]) => id)
    .sort();
}

/** What to ask the store for: subscriptions and one-time products, by the ids
 *  `getProducts` understands. Google subscriptions are asked for by both
 *  `sub:basePlan` and `sub` (the SDK resolves Play products by subscription id
 *  and returns one product per base plan); results are matched by identifier. */
export function productQueries(store: AppStore, response: AppOffersResponse): { subscriptions: string[]; oneTime: string[] } {
  const subscriptions = new Set<string>();
  for (const offer of [response.pro, response.pro_plus ?? null, response.max]) {
    if (!offer) continue;
    subscriptions.add(offer.product_id);
    if (store === "google" && offer.product_id.includes(":")) subscriptions.add(offer.product_id.split(":")[0]);
  }
  return { subscriptions: [...subscriptions], oneTime: response.basic ? [response.basic.product_id] : [] };
}

/** Does buying this plan end a running web plan? Pro / Pro Plus / Max yes, Basic no. */
export function endsWebPlanFor(planId: PlanId): boolean {
  return planId !== "basic";
}
