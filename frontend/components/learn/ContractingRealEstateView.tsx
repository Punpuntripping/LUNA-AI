import { Building2, Gavel, Home, Landmark, Scale } from "lucide-react";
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
 * «ريحان والمقاولات والعقار» — the landing page of the contractors +
 * real-estate X campaign (/learn/contracting-real-estate). Sources, in the
 * marketing repo's `marketing_content/X/ads/`:
 *   contractors_pains_ads_ar.md               the 20 ads (G1–G5, M1–M5, S1–S10)
 *   contractors_pains_deepsearch_results_ar.md what Rayhan's answers to the 20
 *                                              hooks cited (2026-12-19)
 * Same layout as /learn/commercial-disputes (the shared campaign blocks).
 *
 * THREE READERS, three sections: the contractor (#contractors), the person
 * building a home (#building), the property buyer (#buyers).
 *
 * EVERY AD LANDS ON AN ANCHOR — the ids below go in the ads' URLs, so never
 * rename one without the campaign:
 *   G1 #building · G2 #buyers · G3 #contractors · G4 #building · G5 #buyers
 *   M1 #late-dues · M2 #contractors · M3 #off-plan · M4 #occupancy · M5 #floors
 *   S1 #subcontractor · S2 #no-contract · S3 #etimad · S4 #insurance
 *   S5 #occupancy · S6 #floors · S7 #fines · S8 #off-plan · S9 #defects · S10 #land
 *
 * Voice: body in MSA; card headlines are the ads' own hooks in dialect, word
 * for word. Each «ما ينظر فيه ريحان» line claims only what that hook's checked
 * answer actually cited (the results file):
 *   - Judgments are promised only where the answer brought matching ones:
 *     M1/S1 (contractor dues, subcontractors), S6 (refused building permits,
 *     ديوان المظالم), S10 (land sales). NOT S8 (the base has 3 off-plan
 *     rulings), NOT S9 (its rulings were about cars), NOT S4/S7.
 *   - S3's 70% threshold is verified but stays off the page, as in the ad.
 *   - S4 names the بلدي service, not a law: no law was verified for it.
 *   - نظام البلديات والقرى is never named: no answer cited it.
 *
 * COUNTS — the numbers the PUBLIC pages show on 2026-12-19, rounded DOWN:
 *   regulations: /library/real-estate 173 + /library/municipalities-urban-
 *     planning 386 + /library/housing 154 = 713 shown; the three sectors hold
 *     580 distinct documents (they overlap) → «+550», under both
 *   /judgments/courts/المحكمة-التجارية 19,243 → «+19,000»; 6,244 of the
 *     `cases` rows mention a contractor → «آلاف الأحكام في نزاعات المقاولين»
 *   /library/real-estate/judgments 1,126 → «+1,100»
 *   /judgments/courts/ديوان-المظالم-إدارية 2,164 → «+2,100»
 *   /library/municipalities-urban-planning/compliance 141 → «+140»
 * Re-read the pages before changing a digit; never round up.
 *
 * Never: «يغنيك عن المحامي», «استشارة قانونية», guarantees, prices, the
 * trial's length. «البحث الشامل» is paid-plans only: never put «مجاناً» next
 * to it.
 */

const COMMERCIAL_COURT_HREF = "/judgments/courts/المحكمة-التجارية";
const GRIEVANCES_ADMIN_HREF = "/judgments/courts/ديوان-المظالم-إدارية";

const HERO_COUNTS: readonly HeroCount[] = [
  { value: "+550", label: "نظام ولائحة ذات علاقة" },
  { value: "+19,000", label: "حكم من المحكمة التجارية" },
  { value: "+1,100", label: "حكم في قضايا عقارية" },
];

const SOURCES: readonly SourceCard[] = [
  {
    icon: Scale,
    tint: "text-sky-600 dark:text-sky-400",
    name: "الأنظمة ذات العلاقة",
    count: "+550",
    unit: "نظام ولائحة ودليل في العقار والبلديات والإسكان",
    body: "مفهرسة مادةً مادة، ومعها نظام المعاملات المدنية ونظام الإثبات.",
    links: [
      { label: "العقار", href: "/library/real-estate/regulations" },
      { label: "البلديات", href: "/library/municipalities-urban-planning/regulations" },
      { label: "الإسكان", href: "/library/housing/regulations" },
    ],
  },
  {
    icon: Gavel,
    tint: "text-amber-600 dark:text-amber-400",
    name: "أحكام المحكمة التجارية",
    count: "+19,000",
    unit: "حكم",
    body: "ومنها آلاف الأحكام في نزاعات المقاولين، بوقائعها وأسبابها ومنطوقها.",
    links: [{ label: "تصفّحها في المكتبة", href: COMMERCIAL_COURT_HREF }],
  },
  {
    icon: Home,
    tint: "text-amber-600 dark:text-amber-400",
    name: "أحكام القضايا العقارية",
    count: "+1,100",
    unit: "حكم في قطاع العقار",
    body: "في نزاعات الملكية والبيع والإيجار والقسمة.",
    links: [{ label: "تصفّحها في المكتبة", href: "/library/real-estate/judgments" }],
  },
  {
    icon: Landmark,
    tint: "text-rose-600 dark:text-rose-400",
    name: "ديوان المظالم",
    count: "+2,100",
    unit: "حكم من الدوائر الإدارية",
    body: "ومنها أحكام في رفض رخص البناء وفي المخالفات البلدية.",
    links: [{ label: "تصفّحها في المكتبة", href: GRIEVANCES_ADMIN_HREF }],
  },
  {
    icon: Building2,
    tint: "text-emerald-600 dark:text-emerald-400",
    name: "دليل الخدمات الحكومية",
    count: "+140",
    unit: "دليل خدمة في البلديات والتخطيط العمراني",
    body: "خطوات الخدمة وشروطها ومستنداتها، لتعرف كيف تنفّذ ما يقرره النظام.",
    links: [
      { label: "تصفّحها في المكتبة", href: "/library/municipalities-urban-planning/compliance" },
    ],
  },
];

/** In force — checked in contractors_pains_ads_ar.md («Numbers and names»). */
const KEY_LAWS = [
  "نظام المعاملات المدنية",
  "نظام الإثبات",
  "نظام تطبيق كود البناء السعودي",
  "اشتراطات إنشاء المباني السكنية",
  "نظام إجراءات التراخيص البلدية",
  "لائحة الجزاءات عن المخالفات البلدية",
  "نظام بيع وتأجير مشروعات عقارية على الخارطة",
  "نظام التسجيل العيني للعقار",
  "نظام المنافسات والمشتريات الحكومية",
  "نظام تصنيف المقاولين",
] as const;

const LOOKS_AT = "ما ينظر فيه ريحان";
const COMMERCIAL_JUDGMENTS = { kind: "judgments", name: "أحكام المحكمة التجارية" } as const;

// ---------------------------------------------------------------------------
// The contractor — G3 and M2 land on the section.
// ---------------------------------------------------------------------------

const CONTRACTOR_CARDS: readonly CampaignCard[] = [
  {
    id: "late-dues",
    hook: "مستحقاتك عند مالك المشروع متأخرة، وما تدري من وين تبدأ؟",
    bodyLabel: LOOKS_AT,
    body: "ما يثبت حقك في المستحقات، وأين تطالب بها، وتعويضك عن التأخر في الوفاء، وكيف حكمت المحاكم التجارية في مطالبات مثلها.",
    chips: [...laws("نظام المعاملات المدنية"), COMMERCIAL_JUDGMENTS],
  },
  {
    id: "subcontractor",
    hook: "المقاول الرئيسي استلم من المالك، وأنت مقاول الباطن ما وصلك ريال؟",
    bodyLabel: LOOKS_AT,
    body: "ما يثبت حقك وأين تطالب، وكيف حكمت المحاكم التجارية في نزاعات بين مقاول الباطن والمقاول الرئيسي.",
    chips: [...laws("نظام المعاملات المدنية"), COMMERCIAL_JUDGMENTS],
  },
  {
    id: "no-contract",
    hook: "اشتغلت بدون عقد مكتوب، والحين المالك يقول: ما اتفقنا على كذا؟",
    bodyLabel: LOOKS_AT,
    body: "كيف تثبت اتفاقك دون عقد مكتوب، وبأي وسائل الإثبات، وهل يشترط النظام الكتابة لصحة العقد.",
    chips: laws("نظام الإثبات", "نظام المعاملات المدنية"),
  },
  {
    id: "etimad",
    hook: "تقييم أدائك في اعتماد نزل، وخايف توقف عقودك مع الحكومة؟",
    bodyLabel: LOOKS_AT,
    body: "ما يترتب على تقييم الأداء في العقود الحكومية، ومتى يُحال المتعاقد إلى اللجنة المختصة بالنظر في منع التعامل معه، وما تستطيع فعله.",
    chips: laws(
      "نظام المنافسات والمشتريات الحكومية",
      "اللائحة التنفيذية لنظام المنافسات والمشتريات الحكومية",
    ),
  },
];

// ---------------------------------------------------------------------------
// The person building a home — G1 and G4 land on the section.
// ---------------------------------------------------------------------------

const BUILDING_CARDS: readonly CampaignCard[] = [
  {
    id: "insurance",
    hook: "المقاول رافض يفعّل وثيقة التأمين، ويطلب منك مبلغ زيادة؟",
    bodyLabel: LOOKS_AT,
    body: "ما يلزم المقاول في وثيقة التأمين ضد العيوب الخفية، ومن يسدد رسومها، وخطوات الخدمة في منصة بلدي.",
    chips: [{ kind: "service", name: "طلب تأمين ضد العيوب الخفية · بلدي" }],
  },
  {
    id: "occupancy",
    hook: "خلّصت بيتك، والكهرباء الدائمة واقفة على شهادة الإشغال؟",
    bodyLabel: LOOKS_AT,
    body: "ما تتطلبه شهادة الإشغال وما قد يعطّلها، ولماذا يتوقف عليها إيصال التيار الدائم، والمدة التي يلزم البت فيها في طلبك.",
    chips: laws(
      "نظام تطبيق كود البناء السعودي",
      "اللائحة التنفيذية لنظام تطبيق كود البناء السعودي",
    ),
  },
  {
    id: "floors",
    hook: "البلدية سمحت لجيرانك يبنون أدوار أكثر، وأنت رفضت طلبك؟",
    bodyLabel: LOOKS_AT,
    body: "اشتراطات البناء في حالتك من عدد الأدوار والارتدادات ونسب البناء، وكيف حكم ديوان المظالم في قرارات رفض رخص البناء.",
    chips: [
      ...laws("اشتراطات إنشاء المباني السكنية"),
      { kind: "judgments", name: "أحكام ديوان المظالم" },
    ],
  },
  {
    id: "fines",
    hook: "بعت بيتك، وبعد سنتين جتك مخالفة بلدية عليه؟",
    bodyLabel: LOOKS_AT,
    body: "من تلزمه المخالفة البلدية بعد بيع العقار، وأثر بقاء رخصة البناء باسمك.",
    chips: laws("لائحة الجزاءات عن المخالفات البلدية"),
  },
];

// ---------------------------------------------------------------------------
// The property buyer — G2 and G5 land on the section.
// ---------------------------------------------------------------------------

const BUYER_CARDS: readonly CampaignCard[] = [
  {
    id: "off-plan",
    hook: "اشتريت على الخارطة، والمطور أخّر التسليم ويتحجج؟",
    bodyLabel: LOOKS_AT,
    body: "حقك في التعويض إذا تأخر المطور عن التسليم دون سبب خارج عن إرادته، وما يحمي أموالك في حساب الضمان.",
    chips: laws(
      "نظام بيع وتأجير مشروعات عقارية على الخارطة",
      "اللائحة التنفيذية لنظام بيع وتأجير مشروعات عقارية على الخارطة",
    ),
  },
  {
    id: "defects",
    hook: "اشتريت بيت، وبعد ما سكنت طلعت فيه عيوب محد قال لك عنها؟",
    bodyLabel: LOOKS_AT,
    body: "ضمان البائع للعيب الخفي ولو لم يكن عالماً به، ومتى لا يضمنه، وما لك على البائع.",
    chips: laws("نظام المعاملات المدنية"),
  },
  {
    id: "land",
    hook: "اشتريت أرض، وبعدين اكتشفت إنها مخصصة لمرفق حكومي؟",
    bodyLabel: LOOKS_AT,
    body: "موقفك من العقد قبل أن تدفع باقي الثمن، وأثر علمك بحال الأرض وقت الشراء، وكيف حكمت المحاكم في نزاعات مثلها.",
    chips: [
      ...laws("نظام المعاملات المدنية"),
      { kind: "judgments", name: "أحكام في نزاعات مثلها" },
    ],
  },
];

export function ContractingRealEstateView() {
  return (
    <main>
      <CampaignHero
        badge="المقاولات والعقار"
        title="ريحان والمقاولات والعقار"
        opening={
          <>
            مقاول لديك خلاف مع مالك المشروع؟ أو تبني بيتك، أو اشتريت عقاراً أو
            أرضاً؟ <span className="text-primary">ريحان لك.</span>
          </>
        }
        sub="يجيبك من نظام المعاملات المدنية وأنظمة البلديات والبناء والعقار، ومن أحكام المحكمة التجارية وديوان المظالم، وكل نقطة في جوابه بمصدرها."
        buttons={[
          { label: "أنا مقاول", href: "#contractors" },
          { label: "أبني بيتي", href: "#building" },
          { label: "اشتريت عقاراً", href: "#buyers" },
        ]}
        counts={HERO_COUNTS}
      />

      <SourcesSection
        id="sources"
        title="يبحث في مصادر المقاولات والعقار"
        cards={SOURCES}
        keyLaws={KEY_LAWS}
      />

      <CardsSection
        id="contractors"
        eyebrow="أنا مقاول"
        title="للمقاول"
        intro="خلافك مع مالك المشروع أو المقاول الرئيسي، أو مع جهة حكومية تعاقدت معها: ما لك وما عليك، وأين تطالب."
        cards={CONTRACTOR_CARDS}
        muted
      />

      <CardsSection
        id="building"
        eyebrow="أبني بيتي"
        title="لمن يبني بيته"
        intro="مع المقاول ومع البلدية: من رخصة البناء إلى شهادة الإشغال."
        cards={BUILDING_CARDS}
      />

      <CardsSection
        id="buyers"
        eyebrow="اشتريت عقاراً"
        title="لمن اشترى عقاراً"
        intro="على الخارطة أو جاهزاً، بيتاً أو أرضاً: ما لك على المطور والبائع."
        cards={BUYER_CARDS}
        columns={3}
        muted
      />

      <HowSection field="المقاولات والعقار" />
      <ComprehensiveSection muted />
      <ClosingSection headline="مقاولاً كنت أو مالكاً أو مشترياً: ابدأ بسؤالك" />
    </main>
  );
}
