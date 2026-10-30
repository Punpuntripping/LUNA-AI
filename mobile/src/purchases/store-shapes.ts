// The parts of react-native-purchases 10.16.0's store objects the paywall
// reads (`PurchasesStoreProduct`, `SubscriptionOption`, `PricingPhase`,
// `PurchasesStoreProductDiscount`, `PurchasesIntroPrice`), as plain structural
// types: the SDK's own objects are assignable to them (`offers.ts` asserts it at
// compile time), while the pure modules and their node tests never load the SDK.
// String-enum fields (PERIOD_UNIT, PRODUCT_CATEGORY…) are typed `string` here.

export interface StorePeriodShape {
  /** `DAY` | `WEEK` | `MONTH` | `YEAR` | `UNKNOWN`. */
  readonly unit: string;
  readonly value: number;
  /** ISO 8601, e.g. `P1M`. */
  readonly iso8601: string;
}

export interface StorePriceShape {
  /** 1,000,000 micro-units = 1 unit of the currency. */
  readonly amountMicros: number;
  readonly currencyCode: string;
}

/** Google Play pricing phase (an offer's discounted months, then the base price). */
export interface StorePricingPhaseShape {
  readonly billingPeriod: StorePeriodShape;
  /** Number of `billingPeriod`s the phase lasts; null for the infinite (full-price) phase. */
  readonly billingCycleCount: number | null;
  readonly price: StorePriceShape;
}

/** Google Play base plan (`id` = basePlanId) or offer (`id` = `basePlanId:offerId`). */
export interface StoreSubscriptionOptionShape {
  readonly id: string;
  readonly isBasePlan: boolean;
  readonly pricingPhases: readonly StorePricingPhaseShape[];
  readonly fullPricePhase: StorePricingPhaseShape | null;
}

/** Apple intro price or promotional offer: `price` per period, for `cycles` periods. */
export interface StoreDiscountPhaseShape {
  readonly price: number;
  readonly cycles: number;
  /** `DAY` | `WEEK` | `MONTH` | `YEAR`. */
  readonly periodUnit: string;
  readonly periodNumberOfUnits: number;
}

/** Apple promotional offer: `identifier` = the Promotional Offer Product Code. */
export interface StoreDiscountShape extends StoreDiscountPhaseShape {
  readonly identifier: string;
}

export interface StoreProductShape {
  /** Apple product id; Google `subId:basePlanId` for subscriptions, plain id for one-time products. */
  readonly identifier: string;
  /** Apple: the regular price. Google: the DEFAULT option's price — may be an
   *  offer, so never the regular price of a subscription. */
  readonly price: number;
  readonly currencyCode: string;
  /** ISO 8601 (`P1M`); null for one-time products. */
  readonly subscriptionPeriod: string | null;
  /** Apple intro offer, or null. */
  readonly introPrice: StoreDiscountPhaseShape | null;
  /** Apple promotional offers; null on Android. */
  readonly discounts: readonly StoreDiscountShape[] | null;
  /** Google base plan + offers; null on iOS and for one-time products. */
  readonly subscriptionOptions: readonly StoreSubscriptionOptionShape[] | null;
}
