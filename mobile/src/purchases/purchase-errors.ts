import { PAYWALL_COPY } from "./catalog";

// RevenueCat SDK errors → Arabic (plan 08 §4.1 P5), pure. A user cancel is
// silent; everything else gets an Arabic line — never the SDK's English text,
// which is not shown and never logged (it can quote ids).

/** `PURCHASES_ERROR_CODE` values of react-native-purchases 10.16.0
 *  (@revenuecat/purchases-typescript-internal 19.17.0 `generated/error-codes`).
 *  The test asserts these equal the SDK's enum, so an SDK bump that renumbers
 *  fails `npm test` instead of mis-mapping a cancel. */
export const PURCHASE_ERROR_CODES = {
  UNKNOWN_ERROR: "0",
  PURCHASE_CANCELLED_ERROR: "1",
  STORE_PROBLEM_ERROR: "2",
  PURCHASE_NOT_ALLOWED_ERROR: "3",
  PURCHASE_INVALID_ERROR: "4",
  PRODUCT_NOT_AVAILABLE_FOR_PURCHASE_ERROR: "5",
  PRODUCT_ALREADY_PURCHASED_ERROR: "6",
  RECEIPT_ALREADY_IN_USE_ERROR: "7",
  NETWORK_ERROR: "10",
  RECEIPT_IN_USE_BY_OTHER_SUBSCRIBER_ERROR: "13",
  OPERATION_ALREADY_IN_PROGRESS_ERROR: "15",
  INELIGIBLE_ERROR: "18",
  PAYMENT_PENDING_ERROR: "20",
  CONFIGURATION_ERROR: "23",
  PRODUCT_REQUEST_TIMED_OUT_ERROR: "32",
  INVALID_PROMOTIONAL_OFFER_ERROR: "34",
  OFFLINE_CONNECTION_ERROR: "35",
  PURCHASE_BELONGS_TO_OTHER_USER: "40",
} as const;

const C = PURCHASE_ERROR_CODES;

export const PURCHASE_MESSAGES = {
  network: "تعذّر الاتصال بالمتجر — تحقق من اتصالك وحاول مجدداً",
  store: "حدثت مشكلة في المتجر، حاول مجدداً بعد قليل",
  pending: "الدفع قيد المراجعة — سيُفعَّل اشتراكك عند اكتماله",
  notAllowed: "الشراء غير مسموح على هذا الجهاز أو الحساب",
  invalid: "تعذّر إتمام الشراء — تحقق من طريقة الدفع في حسابك بالمتجر",
  alreadyOwned: "هذا الاشتراك مُشترى مسبقاً — جرّب «استعادة المشتريات»",
  otherAccount: "هذه المشتريات مرتبطة بحساب آخر في ريحان",
  productUnavailable: "هذه الباقة غير متاحة للشراء حالياً",
  offerUnavailable: PAYWALL_COPY.offerUnavailable,
  inProgress: "هناك عملية شراء قيد التنفيذ، انتظر قليلاً",
  disabled: PAYWALL_COPY.disabled,
  generic: "تعذّر إتمام الشراء، حاول مجدداً",
  restoreGeneric: "تعذّر استعادة المشتريات، حاول مجدداً",
} as const;

const BY_CODE: Readonly<Record<string, string>> = {
  [C.NETWORK_ERROR]: PURCHASE_MESSAGES.network,
  [C.OFFLINE_CONNECTION_ERROR]: PURCHASE_MESSAGES.network,
  [C.STORE_PROBLEM_ERROR]: PURCHASE_MESSAGES.store,
  [C.PRODUCT_REQUEST_TIMED_OUT_ERROR]: PURCHASE_MESSAGES.store,
  [C.PAYMENT_PENDING_ERROR]: PURCHASE_MESSAGES.pending,
  [C.PURCHASE_NOT_ALLOWED_ERROR]: PURCHASE_MESSAGES.notAllowed,
  [C.PURCHASE_INVALID_ERROR]: PURCHASE_MESSAGES.invalid,
  [C.PRODUCT_ALREADY_PURCHASED_ERROR]: PURCHASE_MESSAGES.alreadyOwned,
  [C.RECEIPT_ALREADY_IN_USE_ERROR]: PURCHASE_MESSAGES.otherAccount,
  [C.RECEIPT_IN_USE_BY_OTHER_SUBSCRIBER_ERROR]: PURCHASE_MESSAGES.otherAccount,
  [C.PURCHASE_BELONGS_TO_OTHER_USER]: PURCHASE_MESSAGES.otherAccount,
  [C.PRODUCT_NOT_AVAILABLE_FOR_PURCHASE_ERROR]: PURCHASE_MESSAGES.productUnavailable,
  [C.INELIGIBLE_ERROR]: PURCHASE_MESSAGES.offerUnavailable,
  [C.INVALID_PROMOTIONAL_OFFER_ERROR]: PURCHASE_MESSAGES.offerUnavailable,
  [C.OPERATION_ALREADY_IN_PROGRESS_ERROR]: PURCHASE_MESSAGES.inProgress,
  [C.CONFIGURATION_ERROR]: PURCHASE_MESSAGES.disabled,
};

/** The SDK's error code (`"10"`), or null for anything that is not an SDK error. */
export function purchaseErrorCode(err: unknown): string | null {
  if (!err || typeof err !== "object") return null;
  const code = (err as { code?: unknown }).code;
  if (typeof code === "string" && /^\d+$/.test(code)) return code;
  if (typeof code === "number" && Number.isInteger(code)) return String(code);
  return null;
}

export type PurchaseFailure = { kind: "cancelled" } | { kind: "error"; message: string };

/** A rejected purchase → silent (user cancel) or an Arabic message. */
export function describePurchaseError(err: unknown): PurchaseFailure {
  const code = purchaseErrorCode(err);
  const cancelled =
    code === C.PURCHASE_CANCELLED_ERROR ||
    (!!err && typeof err === "object" && (err as { userCancelled?: unknown }).userCancelled === true);
  if (cancelled) return { kind: "cancelled" };
  return { kind: "error", message: (code !== null && BY_CODE[code]) || PURCHASE_MESSAGES.generic };
}

/** A rejected restore → an Arabic message (a cancelled restore says nothing). */
export function describeRestoreError(err: unknown): string | null {
  const failure = describePurchaseError(err);
  if (failure.kind === "cancelled") return null;
  return failure.message === PURCHASE_MESSAGES.generic ? PURCHASE_MESSAGES.restoreGeneric : failure.message;
}
