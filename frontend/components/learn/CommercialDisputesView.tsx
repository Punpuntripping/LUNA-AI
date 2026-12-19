import { Building2, Gavel, Landmark, Megaphone, Scale } from "lucide-react";
import {
  CampaignHero,
  CardsSection,
  ClosingSection,
  ComprehensiveSection,
  HowSection,
  SourcesSection,
  laws,
  type CampaignCard,
  type HeroCount,
  type SourceCard,
} from "@/components/learn/campaign/CampaignBlocks";

/**
 * «ريحان والمنازعات التجارية» — the landing page of the corporate X campaign
 * (/learn/commercial-disputes). Spec + copy: the marketing repo,
 * `marketing_content/X/ads/landing_commercial_disputes_ar.md` (2026-12-19).
 * Layout: the shared campaign blocks (`campaign/CampaignBlocks.tsx`), which
 * follow /learn/deep-search.
 *
 * EVERY AD LANDS ON ITS OWN ANCHOR — the ids below are in the ads' URLs, so
 * never rename one without the campaign:
 *   G1 → top · G2 #judgments (the sources section) · G3 #debts · M1 #partners
 *   M2 #family · S1 #partner-accounts · S2 #invoices · S3 #business-sale
 *   S4 #enforcement · S5 #dormant-company · L1/L2 #lawyers
 *
 * Voice: body in MSA (the landing voice); card headlines are the ads' own
 * hooks in dialect, word for word, so the reader sees the line they tapped.
 *
 * COUNTS — the numbers the PUBLIC library pages show on 2026-12-19, rounded
 * DOWN, so a reader who clicks through sees a bigger number, never a smaller:
 *   /library/commercial-transactions/regulations 779 → «+770»
 *     (/library/corporate-governance-investment/regulations 411 → «+400»)
 *   /judgments/courts/المحكمة-التجارية 19,243 → «+19,000»
 *     (the `cases` table holds 20,334; the page wins)
 *   /judgments/courts/ديوان-المظالم-تجارية 2,605 → «+2,600»
 *   /library/commercial-transactions/circulars 162 → «+160»
 *   /library/commercial-transactions/compliance 108 → «+100»
 * Re-read the pages before changing a digit; never round up.
 *
 * Never: «يغنيك عن المحامي», «استشارة قانونية», guarantees, prices, the
 * trial's length. «البحث الشامل» is paid-plans only: never put «مجاناً» next
 * to it.
 */

const COMMERCIAL_COURT_HREF = "/judgments/courts/المحكمة-التجارية";
const GRIEVANCES_COMMERCIAL_HREF = "/judgments/courts/ديوان-المظالم-تجارية";
const SECTOR = "/library/commercial-transactions";

const HERO_COUNTS: readonly HeroCount[] = [
  { value: "+770", label: "نظام ولائحة ذات علاقة" },
  { value: "+19,000", label: "حكم من المحكمة التجارية" },
  { value: "+2,600", label: "حكم من ديوان المظالم" },
];

const SOURCES: readonly SourceCard[] = [
  {
    icon: Scale,
    tint: "text-sky-600 dark:text-sky-400",
    name: "الأنظمة ذات العلاقة",
    count: "+770",
    unit: "نظام ولائحة ودليل في المعاملات التجارية",
    body: "ومعها أكثر من 400 في حوكمة الشركات والاستثمار، مفهرسة مادةً مادة.",
    links: [{ label: "تصفّحها في المكتبة", href: `${SECTOR}/regulations` }],
  },
  {
    icon: Gavel,
    tint: "text-amber-600 dark:text-amber-400",
    name: "أحكام المحكمة التجارية",
    count: "+19,000",
    unit: "حكم",
    body: "بوقائعها وأسبابها ومنطوقها، مع رابط مصدر الحكم من وزارة العدل.",
    links: [{ label: "تصفّحها في المكتبة", href: COMMERCIAL_COURT_HREF }],
  },
  {
    icon: Landmark,
    tint: "text-rose-600 dark:text-rose-400",
    name: "ديوان المظالم",
    count: "+2,600",
    unit: "حكم من الدوائر التجارية",
    body: "أحكام الدوائر التجارية في ديوان المظالم، لتجد السوابق الأقرب إلى واقعتك.",
    links: [{ label: "تصفّحها في المكتبة", href: GRIEVANCES_COMMERCIAL_HREF }],
  },
  {
    icon: Megaphone,
    tint: "text-violet-600 dark:text-violet-400",
    name: "التعاميم",
    count: "+160",
    unit: "تعميم في المعاملات التجارية",
    body: "التعاميم الرسمية من الجهات الحكومية، وفيها كيف تُطبَّق الأنظمة في الواقع.",
    links: [{ label: "تصفّحها في المكتبة", href: `${SECTOR}/circulars` }],
  },
  {
    icon: Building2,
    tint: "text-emerald-600 dark:text-emerald-400",
    name: "دليل الخدمات الحكومية",
    count: "+100",
    unit: "دليل خدمة في المعاملات التجارية",
    body: "خطوات الخدمة وشروطها ومستنداتها، لتعرف كيف تنفّذ ما يقرره النظام.",
    links: [{ label: "تصفّحها في المكتبة", href: `${SECTOR}/compliance` }],
  },
];

const KEY_LAWS = [
  "نظام الشركات",
  "لائحة حوكمة الشركات",
  "نظام المحاكم التجارية",
  "نظام الإثبات",
  "نظام التنفيذ",
  "نظام المعاملات المدنية",
  "نظام السجل التجاري",
  "نظام الإفلاس",
] as const;

const LAWYER_CARDS: readonly CampaignCard[] = [
  {
    hook: "الحكم صدر ضد موكلك في دعوى تجارية؟",
    body: "ارفع الحكم لريحان، يطلع لك أوجه الاعتراض عليه، ولكل وجه النظام والسابقة التي تسنده.",
    note: "«البحث الشامل» — في باقات الاحترافية، والاحترافية بلس، والقصوى",
    link: { label: "كيف يعمل البحث الشامل", href: "/learn/comprehensive-search" },
  },
  {
    hook: "تبحث عن سابقة تجارية تسند دفعك؟",
    body: "ابحث في أكثر من 19 ألف حكم من المحكمة التجارية وأكثر من 2,600 حكم من الدوائر التجارية في ديوان المظالم، مع رابط مصدر الحكم من وزارة العدل.",
    link: { label: "تصفّح أحكام المحكمة التجارية", href: COMMERCIAL_COURT_HREF },
  },
  {
    hook: "مذكرة في نزاع تجاري والجلسة قريبة؟",
    body: "أعطِ ريحان الوقائع والطلبات، ويعطيك مسودة أولى منظّمة تبني عليها، كل نقطة فيها بمرجعها، وتراجعها أنت.",
  },
  {
    hook: "تفكر تحوّل مكتبك إلى شركة مهنية؟",
    body: "ريحان يوضح لك الطريق: من ترخيصك في ناجز إلى التحول من مؤسسة فردية إلى شركة في المركز السعودي للأعمال.",
    link: {
      label: "اقرأ الخطوات",
      href: "/blog/law-office-to-company-saudi-arabia-requirements",
    },
  },
];

// Ordered by how many posts carried the pain, partners first.
const LOOKS_AT = "ما ينظر فيه ريحان";

const SITUATIONS: readonly CampaignCard[] = [
  {
    id: "partners",
    hook: "عندك خلاف مع شريكك في الشركة؟",
    bodyLabel: LOOKS_AT,
    body: "حقوقك كشريك في الإدارة والأرباح والخروج من الشركة، والطرق النظامية لحل الخلاف، وكيف حكمت المحاكم التجارية في خلافات مشابهة.",
    chips: laws("نظام الشركات", "لائحة حوكمة الشركات", "نظام المحاكم التجارية"),
  },
  {
    id: "family",
    hook: "شركتكم عائلية، والخلاف بدأ بين الإخوان؟",
    bodyLabel: LOOKS_AT,
    body: "حدود صلاحيات المدير، وحقوق بقية الشركاء في محاسبته، وما يترتب على سكوتهم عن تجاوزاته.",
    chips: laws("نظام الشركات", "لائحة حوكمة الشركات"),
  },
  {
    id: "partner-accounts",
    hook: "شريكك ماسك الإدارة، وكل ما طلبت الحسابات قال: بعدين؟",
    bodyLabel: LOOKS_AT,
    body: "حقك كشريك في الاطلاع على دفاتر الشركة ومستنداتها، وما تفعله إذا رفض المدير، وما يجب تحديده في طلبك حتى لا يُرد.",
    chips: laws("نظام الشركات", "نظام المحاكم التجارية"),
  },
  {
    id: "invoices",
    hook: "عندك فواتير وكشف حساب، والعميل منكر الدين؟",
    bodyLabel: LOOKS_AT,
    body: "ما يُعتد به في إثبات الدين التجاري، وكيف تعاملت المحاكم مع الفواتير والمراسلات وإثبات التسليم.",
    chips: laws("نظام الإثبات", "نظام المحاكم التجارية"),
  },
  {
    id: "business-sale",
    hook: "بعت محلك، والمشتري دفع جزء وصار ينكر الباقي؟",
    bodyLabel: LOOKS_AT,
    body: "كيف يُثبت باقي الثمن، وحجية الاتفاق الشفهي والرسائل الإلكترونية، وأحكام المحاكم التجارية في نزاعات بيع المنشآت.",
    chips: laws("نظام الإثبات", "نظام المعاملات المدنية"),
  },
  {
    id: "enforcement",
    hook: "معك حكم بمبلغ، والمدين نقل أملاكه باسم غيره؟",
    bodyLabel: LOOKS_AT,
    body: "ما يتيحه نظام التنفيذ عند امتناع المدين، وموقف النظام من تصرفاته في أمواله بعد الدعوى.",
    chips: laws("نظام التنفيذ", "نظام المعاملات المدنية"),
  },
  {
    id: "debts",
    hook: "لك فلوس عند عميل أو شريك، وما تدري من وين تبدأ؟",
    bodyLabel: LOOKS_AT,
    body: "الطريق النظامي للمطالبة بالدين التجاري: الإثبات، والجهة المختصة، والمدد، ثم التنفيذ بعد الحكم.",
    chips: laws("نظام المحاكم التجارية", "نظام الإثبات", "نظام التنفيذ"),
  },
  {
    id: "dormant-company",
    hook: "شركتك واقفة عن النشاط، وما رفعت قوائمها المالية؟",
    bodyLabel: LOOKS_AT,
    body: "ما يلزم الشركة المتوقفة نظاماً: إيداع القوائم المالية، والتصفية، وشطب السجل.",
    chips: laws("نظام الشركات", "نظام السجل التجاري"),
  },
];

export function CommercialDisputesView() {
  return (
    <main>
      <CampaignHero
        badge="المنازعات التجارية"
        title="ريحان والمنازعات التجارية"
        opening={
          <>
            محامٍ مختص بالمنازعات التجارية؟ أو رائد أعمال لديك منازعة، أو تريد
            أن تعرف حقوقك؟ <span className="text-primary">ريحان لك.</span>
          </>
        }
        sub="يجيبك من نظام الشركات والأنظمة التجارية ومن أكثر من 19 ألف حكم صادر من المحكمة التجارية، وكل نقطة في جوابه بمصدرها."
        buttons={[
          { label: "أنا محامٍ", href: "#lawyers" },
          { label: "أنا رائد أعمال", href: "#situations" },
        ]}
        counts={HERO_COUNTS}
      />

      {/* G2 lands on the sources (#judgments). */}
      <SourcesSection
        id="judgments"
        title="يبحث في مصادر المنازعات التجارية"
        cards={SOURCES}
        keyLaws={KEY_LAWS}
      />

      {/* L1/L2 land on #lawyers. */}
      <CardsSection
        id="lawyers"
        eyebrow="أنا محامٍ"
        title="للمحامي المختص بالمنازعات التجارية"
        cards={LAWYER_CARDS}
        muted
      />

      <CardsSection
        id="situations"
        eyebrow="أنا رائد أعمال"
        title="رائد أعمال؟ هذه مواقف نسمعها كل يوم"
        cards={SITUATIONS}
      />

      <HowSection field="المنازعات التجارية" muted />
      <ComprehensiveSection />
      <ClosingSection headline="محامياً كنت أو رائد أعمال: ابدأ بسؤالك" muted />
    </main>
  );
}
