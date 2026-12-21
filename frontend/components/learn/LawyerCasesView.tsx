import {
  CampaignHero,
  CardsSection,
  ClosingSection,
  ComprehensiveSection,
  HowSection,
  laws,
  type CampaignCard,
  type HeroCount,
} from "@/components/learn/campaign/CampaignBlocks";

/**
 * «ريحان في قضاياك» — the landing page of the X campaign x2610w (follower
 * look-alikes of @wal_k9, 18 ads on the V8 / V10 / V11 / V12 / V13 clips,
 * 2026-10-07), /learn/lawyer-cases. Same blocks as /learn/commercial-disputes.
 * Sources, in the marketing repo:
 *   marketing_content/X/ads/flights/2026-10-07_wal_k9.json   the 18 ad texts
 *   marketing_content/X/videos/v8_source_clips/data/v8a_tasattur.js, v8b_litigation.js
 *   marketing_content/X/videos/v10_chat_vs_source/data/v10a_contractor_delay.js
 *   marketing_content/X/videos/v11_hook_clips/data/v11b_*.js, v11d_*.js
 *   marketing_content/X/videos/v12_decisive_article/data/v12a/b/c_*.js
 *   marketing_content/X/videos/v13_new_sector/data/v13a_property.js, v13b_contractor.js
 *
 * EVERY AD LANDS ON AN ANCHOR — never rename one without the campaign:
 *   K1 #travel-ban · K2 #loan-witnesses · K3 #company-conversion ·
 *   R3a R3b K4 #penalty-clause · L4 K5 #precedents · L1a L1b #lease-defects ·
 *   C1a #verify-party · S1a S1b S2 #property · S3a S3b #contractor-classification ·
 *   W1a W1b #labor-tasattur
 * (R1a/b, R2a/b and R4 were retired 2026-10-07: their hooks were not in the videos.)
 *
 * CLAIMS — re-checked 2026-12-21:
 *   - Quotes in «» are verbatim (digits in Latin, the app's lint rule): لائحة المحاكم التجارية م113, نظام الإثبات م66,
 *     نظام الشركات م220/3 (from the answers' sources, V12, 2026-10-03); نظام
 *     تصنيف المقاولين م15 (chunks_v2); the 1441هـ ruling and نظام العمل م39 as
 *     the published articles quote them. م179 of نظام المعاملات المدنية is
 *     paraphrased from chunks_v2 (17642_reg_070).
 *   - The 753,000 ruling: case 4571271397 (التجارية ببريدة، 1446هـ), as V12b.
 *   - Penalty clause: NO ruling is named. The V10 source (a blog_posts token)
 *     404s now and its case summary was never checked against the case.
 *   - Property: no article-level rules. V13a's notes show the Makkah/Madinah
 *     rule has exceptions (companies under م3/1); the card names the topics only.
 *   - Labour: no fine amount. The 20,000 came from a support-labour table.
 *   - No writer promise (L1a «يكتبلك هي»): الكاتب is paid plans only.
 *   - No «أول تحليل علينا» (K1–K5): never verified as an offer.
 *   - Links: published articles (public, approved, 200 on 2026-12-21) or the
 *     library. The three blog_posts tokens of V10a / V13a / V13b 404 now.
 *
 * COUNTS — /vs-chatgpt's, live production rows on 2026-12-20, rounded DOWN.
 * Never: «يغنيك عن المحامي», «استشارة قانونية», guarantees, prices, the
 * trial's length.
 */

const HERO_COUNTS: readonly HeroCount[] = [
  { value: "+2,900", label: "نظام ولائحة سارية" },
  { value: "+37,000", label: "حكم قضائي" },
  { value: "+1,800", label: "تعميم رسمي" },
];

const COMMERCIAL_JUDGMENTS = { kind: "judgments", name: "أحكام المحكمة التجارية" } as const;

// ---------------------------------------------------------------------------
// The decisive article — the «كم بتدفع على…» ads (K1–K4) and R3.
// ---------------------------------------------------------------------------

const DECISIVE_CARDS: readonly CampaignCard[] = [
  {
    id: "travel-ban",
    hook: "كم بتدفع على مادة تنقذ طلب منع سفر بمليون؟",
    body: "اللائحة التنفيذية لنظام المحاكم التجارية (المادة 113): يجب أن يرافق طلب المنع من السفر تقديم «ضمان نقدي لا يقل عن 2٪ من قيمة المطالبة الأصلية». ورفضت المحكمة التجارية طلب منع سفر لعدم استيفاء الشروط، وخاصة عدم تقديم الضمان المالي المطلوب.",
    chips: [...laws("اللائحة التنفيذية لنظام المحاكم التجارية"), COMMERCIAL_JUDGMENTS],
    link: {
      label: "اقرأ: منع السفر، شروطه والتعويض عنه",
      href: "/blog/saudi-travel-ban-nature-conditions-compensation",
    },
  },
  {
    id: "loan-witnesses",
    hook: "كم بتدفع على مادة تثبت قرض مليون بلا عقد؟",
    body: "نظام الإثبات (المادة 66): كل تصرف تزيد قيمته على مائة ألف ريال يجب أن يثبت بالكتابة، و«لا تقبل شهادة الشهود» في إثباته ما لم يوجد اتفاق أو نص يقضي بغير ذلك. فاعرف قبل أن ترفع الدعوى بأي دليل تثبت القرض.",
    chips: laws("نظام الإثبات"),
    link: {
      label: "اقرأ: تقادم الديون وإثباتها",
      href: "/blog/تقادم-الديون-وإثباتها-دون-توثيق-في-النظام-السعودي",
    },
  },
  {
    id: "company-conversion",
    hook: "كم بتدفع على حكم يحسم دين 753 ألف بعد ما صارت المؤسسة شركة؟",
    body: "نظام الشركات (المادة 220): تأسيس الشركة من أصول المؤسسة الفردية لا يبرئ ذمة صاحبها من ديونها السابقة «إلا إذا قبل الدائنون ذلك صراحة». وألزمت المحكمة التجارية ببريدة (1446هـ) المالك شخصياً بدفع 753,000 ريال، لعدم إثباته موافقة الدائنة على تحوّل الدين إلى الشركة.",
    chips: [...laws("نظام الشركات"), COMMERCIAL_JUDGMENTS],
    link: {
      label: "اقرأ: اتحاد الذمة بين المؤسسة الفردية ومالكها",
      href: "/blog/المؤسسة-الفردية-ومالكها-ذمة-واحدة-في-النظام-السعودي-وسبل-تحرير-الأصول-من-الحجوزات-الشخصية",
    },
  },
  {
    id: "penalty-clause",
    hook: "الشرط الجزائي 200 ألف ومكتوب… ليش رفضته المحكمة؟",
    body: "نظام المعاملات المدنية (المادة 179): لا يكون التعويض الاتفاقي مستحقاً إذا أثبت المدين أن الدائن لم يلحقه أي ضرر، وللمحكمة بطلب المدين أن تنقصه إذا كان مبالغاً فيه أو نُفّذ جزء من الالتزام. فالشرط المكتوب وحده لا يضمن الحكم به.",
    chips: [...laws("نظام المعاملات المدنية"), COMMERCIAL_JUDGMENTS],
    link: { label: "اقرأ نظام المعاملات المدنية", href: "/regulations/نظام-المعاملات-المدنية" },
  },
];

// ---------------------------------------------------------------------------
// The precedent that looks like your case — L4/K5, L1, C1.
// ---------------------------------------------------------------------------

const PRECEDENT_CARDS: readonly CampaignCard[] = [
  {
    id: "precedents",
    hook: "تقلّب ساعات عن سابقة تشبه قضيتك؟",
    body: "اكتب وقائع قضيتك لريحان، فيبحث في أكثر من 37 ألف حكم قضائي، ويضع لك المادة والأحكام الأقرب إلى قضيتك، لك وعليك، كل منها بمصدره، في دقائق.",
    link: { label: "تصفّح الأحكام", href: "/judgments" },
  },
  {
    id: "lease-defects",
    hook: "مذكرة فسخ إيجار لعيب… ومطلوبة بكرة. من وين تبدأ؟",
    body: "من أسانيدها: إذا فُسخ عقد الإيجار لعيب جوهري انتهى من تاريخ الفسخ، ولا يلتزم المستأجر بالأجرة بعده. وفسخت المحكمة التجارية عقد إيجار معدات نجارة غير صالحة دون أن تُلزم المستأجر بأجرة متبقية، ورفضت دعوى فسخ لم يقدّم فيها المستأجر بيّنة على عطل حقيقي.",
    chips: [...laws("نظام المعاملات المدنية"), COMMERCIAL_JUDGMENTS],
    link: {
      label: "اقرأ: عيوب العين المؤجرة ومتى يحق الفسخ",
      href: "/blog/saudi-tenant-rights-defects-termination-rent",
    },
  },
  {
    id: "verify-party",
    hook: "قبل لا تتعاقد مع مؤسسة وتورّط نفسك، شوف كيف تتحقق من صفة اللي بيوقّع معك.",
    body: "عللت المحكمة التجارية (1441هـ) بأن «الصفة ركن لصحة العقد، وأن المدعي مسؤول عن التحقق من صفة وصلاحية من تعاقد معه». ووزارة التجارة تتيح الاستعلام عن بيانات السجل التجاري لأي منشأة باسمها أو رقمها.",
    chips: [COMMERCIAL_JUDGMENTS, { kind: "service", name: "الاستعلام عن السجل التجاري · وزارة التجارة" }],
    link: {
      label: "اقرأ: التحقق من الوضع القضائي للشركات",
      href: "/blog/verify-company-litigation-status-saudi-arabia",
    },
  },
];

// ---------------------------------------------------------------------------
// New laws, new sectors — S1/S2, S3, W1.
// ---------------------------------------------------------------------------

const NEW_LAW_CARDS: readonly CampaignCard[] = [
  {
    id: "property",
    hook: "تملّك غير السعوديين للعقار صار ساري. موكلينك بيسألون، جاهز؟",
    bodyLabel: "ما يجيبك عنه ريحان",
    body: "من يحق له التملك من المقيمين والشركات والمستثمرين، وأين، وبأي شروط، وعقوبة المخالفة: من نص النظام نفسه، مادةً مادة.",
    chips: laws("نظام تملك غير السعوديين للعقار"),
    link: {
      label: "اقرأ: الفئات المسموح لها والمناطق والعقوبات",
      href: "/blog/saudi-property-ownership-non-saudis-rules",
    },
  },
  {
    id: "contractor-classification",
    hook: "موكل مقاول سألك عن التصنيف وقلت «أرجع لك»؟ غيرك ردّ.",
    body: "نظام تصنيف المقاولين: من العقوبات «إيقاف التصنيف، والمنع من تجديده لمدة لا تزيد على (خمس) سنوات» (المادة 15)، ويجوز الطعن في قرار اللجنة أمام المحكمة الإدارية (المادة 16).",
    chips: laws("نظام تصنيف المقاولين"),
    link: { label: "اقرأ النظام في المكتبة", href: "/regulations/نظام-تصنيف-المقاولين" },
  },
  {
    id: "labor-tasattur",
    hook: "موكلك شغّل عمالة بدون نقل كفالة؟ ممكن تكون عقوبته غرامة… أو تهمة تستر. الفرق شرط واحد.",
    body: "نظام العمل (المادة 39): «لا يجوز لصاحب العمل توظيف عامل غيره»، ومخالفته مخالفة عمالية تعرّض صاحب العمل للغرامة، ولا تصير تستراً إلا إذا ثبت أن العامل يعمل لحسابه الخاص.",
    chips: laws("نظام العمل", "اللائحة التنفيذية لنظام العمل"),
    link: {
      label: "اقرأ: مخالفة عمالية لا تستر تجاري",
      href: "/blog/تشغيل-العمال-دون-نقل-الخدمات-ليس-تسترا-تجاريا-لكنه-مخالفة-عمالية-مستقلة",
    },
  },
];

export function LawyerCasesView() {
  return (
    <main>
      <CampaignHero
        badge="للمحامي"
        title="ريحان في قضاياك: المادة التي تحسم، والسابقة التي تشبهها"
        opening={
          <>
            محامٍ عندك قضية، وموكل ينتظر ردّك؟{" "}
            <span className="text-primary">ريحان لك.</span>
          </>
        }
        sub="يجيبك من الأنظمة واللوائح ومن أكثر من 37 ألف حكم قضائي، وكل نقطة في جوابه بمصدرها."
        buttons={[
          { label: "المادة التي تحسم", href: "#decisive" },
          { label: "سوابق تشبه قضيتك", href: "#precedents-section" },
          { label: "أنظمة وقطاعات جديدة", href: "#new-laws" },
        ]}
        counts={HERO_COUNTS}
      />

      <CardsSection
        id="decisive"
        eyebrow="كم تدفع على مادة تكسبك القضية؟"
        title="المادة التي تحسم"
        intro="في كثير من القضايا مادة واحدة أو حكم واحد يقلب النتيجة. أمثلة من أجوبة ريحان، كلٌّ بمصدره."
        cards={DECISIVE_CARDS}
        muted
      />

      <CardsSection
        id="precedents-section"
        eyebrow="سوابق تشبه قضيتك"
        title="الحكم الذي يشبه قضيتك"
        intro="اكتب وقائع قضيتك، ويبحث ريحان في أحكام المحاكم عمّا يشبهها، لك وعليك."
        cards={PRECEDENT_CARDS}
        columns={3}
      />

      <CardsSection
        id="new-laws"
        eyebrow="قطاع جديد = موكل جديد"
        title="أنظمة وقطاعات جديدة"
        intro="موكلك يسأل عن نظام جديد أو قطاع لم تعمل فيه؟ ريحان يجيبك من نص النظام نفسه."
        cards={NEW_LAW_CARDS}
        columns={3}
        muted
      />

      <HowSection field="الأنظمة والأحكام" />
      <ComprehensiveSection muted />
      <ClosingSection headline="قضيتك القادمة: ابدأها بسؤال" />
    </main>
  );
}
