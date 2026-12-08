import type { AppStore, PaywallReason } from "@contracts";

// The paywall's words (plan 08 §4.1 P3), pure. Plan names, taglines and feature
// bullets mirror the web's `frontend/lib/pricing.ts` PRICING_PLANS and the
// /pricing page — keep the two in step by hand (the web catalog is not in
// `@contracts`). ⚠ NO PRICE IS WRITTEN HERE: every amount on the paywall comes
// from the store product / offer (`store-pricing.ts`). ⚠ No seat count, batch,
// tier number or closing date anywhere. App offers are uncapped (plan 08 O7,
// 2026-12-02): the intro price is whatever the store's intro offer says.

export type PlanId = "basic" | "pro" | "pro_plus" | "max";

/** Card order on the paywall — the web's /pricing order. */
export const PLAN_ORDER: readonly PlanId[] = ["basic", "pro", "pro_plus", "max"];

export interface PlanCopy {
  id: PlanId;
  nameAr: string;
  tagline: string;
  features: readonly string[];
  /** The «الأكثر شيوعاً» card. */
  highlighted: boolean;
  /** Auto-renewing store subscription (pro / pro_plus / max); Basic is a one-time 7-day purchase. */
  renews: boolean;
}

export const PLAN_COPY: Readonly<Record<PlanId, PlanCopy>> = {
  basic: {
    id: "basic",
    nameAr: "الأساسية",
    tagline: "للبدء والاستخدام الخفيف",
    features: [
      "75 نقطة استخدام طوال الاشتراك (7 أيام)",
      "15 نقطة لكل جلسة (5 ساعات)",
      "50 صفحة استخراج نص",
      "تقارير الباحث ومسودات الكاتب كاملة مع مشاركتها وتصديرها",
      "الوصول الكامل للمكتبة القانونية",
    ],
    highlighted: false,
    renews: false,
  },
  pro: {
    id: "pro",
    nameAr: "الاحترافية",
    tagline: "الأنسب للممارسة اليومية",
    features: [
      "100 نقطة استخدام أسبوعياً",
      "20 نقطة لكل جلسة (5 ساعات)",
      "150 صفحة استخراج نص شهرياً",
      "بحث شامل",
      "وكيل لتحليل المستندات",
      "تقارير الباحث ومسودات الكاتب كاملة مع مشاركتها وتصديرها",
      "الوصول الكامل للمكتبة القانونية",
    ],
    highlighted: true,
    renews: true,
  },
  pro_plus: {
    id: "pro_plus",
    nameAr: "الاحترافية بلس",
    tagline: "لمن يستخدم الأدوات المتقدمة بانتظام",
    features: [
      "250 نقطة استخدام أسبوعياً",
      "50 نقطة لكل جلسة (5 ساعات)",
      "500 صفحة استخراج نص شهرياً",
      "بحث شامل",
      "وكيل لتحليل المستندات",
      "تقارير الباحث ومسودات الكاتب كاملة مع مشاركتها وتصديرها",
      "الوصول الكامل للمكتبة القانونية",
    ],
    highlighted: false,
    renews: true,
  },
  max: {
    id: "max",
    nameAr: "القصوى",
    tagline: "أقصى سعة للقضايا المكثّفة",
    features: [
      "500 نقطة استخدام أسبوعياً",
      "100 نقطة لكل جلسة (5 ساعات)",
      "1000 صفحة استخراج نص شهرياً",
      "حتى 5 محادثات متزامنة",
      "بحث شامل",
      "وكيل لتحليل المستندات",
      "تقارير الباحث ومسودات الكاتب كاملة مع مشاركتها وتصديرها",
      "الوصول الكامل للمكتبة القانونية",
    ],
    highlighted: false,
    renews: true,
  },
};

/** Apple subscription products whose intro eligibility the device reports to
 *  `GET /payments/app-offers` (plan 08 §1.3 seed). Product ids, never prices. */
export const APPLE_SUBSCRIPTION_PRODUCT_IDS: readonly string[] = [
  "rayhan_pro_monthly",
  "rayhan_pro_plus_monthly",
  "rayhan_max_monthly",
];

export const STORE_NAMES: Readonly<Record<AppStore, string>> = {
  apple: "App Store",
  google: "Google Play",
};

export const PAYWALL_COPY = {
  title: "الباقات والأسعار",
  lead: "اختر الباقة الأنسب لك.",
  earlyAdopters: "المشتركون الأوائل",
  seatsLimited: "المقاعد محدودة",
  promoTerms: "تطبق أحكام العروض الترويجية",
  popular: "الأكثر شيوعاً",
  cta: "اشترك الآن",
  current: "باقتك الحالية",
  pointsNote: "تُستهلك النقاط مع كل بحث أو صياغة بحسب حجمها.",
  sarNote: "جميع الأسعار بالريال السعودي.",
  basicNote: "ادفع مرة واحدة — بدون تجديد تلقائي",
  basicCadence: "لمدة 7 أيام",
  /** Web fallback term line (`billingNote`) when the store reports no period. */
  termFallback: "فترة الاشتراك 30 يوماً",
  /** Web `INTRO_OFFER_COPY.basicEnded` — shown when the Basic term's end opened the paywall. */
  basicEnded: "انتهى اشتراكك في الباقة «الأساسية»، وصار هذا العرض متاحاً لك.",
  disabled: "الاشتراك من التطبيق غير متاح حالياً",
  managedByWeb: "اشتراكك مُدار من موقع ريحان",
  endsWebPlan: "سيتوقف تجديد اشتراكك في الموقع ويُعاد إليك المبلغ غير المستخدم إلى بطاقتك",
  confirmTitle: "تأكيد الاشتراك",
  confirmAction: "متابعة الشراء",
  offerUnavailable: "هذا العرض غير متاح حالياً، حاول لاحقاً",
  productUnavailable: "هذه الباقة غير متاحة حالياً في المتجر",
  noPlans: "لا توجد باقات متاحة للشراء حالياً",
  loadError: "تعذّر تحميل الباقات. حاول مرة أخرى.",
  activating: "جارٍ تفعيل اشتراكك…",
  activated: "تم تفعيل اشتراكك",
  activationPending: "سيظهر اشتراكك خلال دقائق",
  restore: "استعادة المشتريات",
  restored: "تمت استعادة مشترياتك",
  restoredPending: "تمت استعادة المشتريات — سيظهر اشتراكك خلال دقائق",
  nothingToRestore: "لا توجد مشتريات لاستعادتها على هذا الحساب",
  manage: "إدارة الاشتراك",
  terms: "الشروط",
  privacy: "الخصوصية",
  offerTerms: "شروط العروض",
} as const;

const PAYWALL_REASONS: readonly PaywallReason[] = [
  "settings",
  "quota",
  "parallel_limit",
  "basic_ended",
  "pricing_link",
  "paid_feature",
];

/** The paywall route's `reason` param, validated (anything else → null). */
export function parsePaywallReason(raw: string | string[] | undefined): PaywallReason | null {
  const value = Array.isArray(raw) ? raw[0] : raw;
  return PAYWALL_REASONS.find((r) => r === value) ?? null;
}

export function managedByStoreLine(store: AppStore): string {
  return `اشتراكك يُدار من ${STORE_NAMES[store]}`;
}

/**
 * «لأول شهر» · «لأول شهرين» · «لأول 3 أشهر» … «لأول 11 شهراً» — the web's
 * `promoMonthsPhrase` (frontend/lib/pricing.ts), Latin digits.
 */
export function promoMonthsPhrase(months: number): string {
  if (months === 1) return "لأول شهر";
  if (months === 2) return "لأول شهرين";
  if (months >= 3 && months <= 10) return `لأول ${months} أشهر`;
  return `لأول ${months} شهراً`;
}

/** «للشهر الأول» · «لأول شهرين» · «لأول 3 أشهر» — the web's `offerSpan`
 *  (frontend/components/promo/intro-offer-content.ts). */
export function offerSpan(months: number): string {
  return months === 1 ? "للشهر الأول" : promoMonthsPhrase(months);
}
