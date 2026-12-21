import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import {
  CampaignHero,
  CardsSection,
  ClosingSection,
  ComprehensiveSection,
  HowSection,
  SectionHeading,
  laws,
  type CampaignCard,
  type HeroCount,
  type SectionAnswer,
  type SolutionStep,
} from "@/components/learn/campaign/CampaignBlocks";

/**
 * «تحديات المحامي في زمن الذكاء الاصطناعي» — the landing page of the X
 * campaign x2610w (follower look-alikes of @wal_k9, 18 ads on the V8 / V10 /
 * V11 / V12 / V13 clips, 2026-10-07), /learn/lawyer-cases.
 *
 * SHAPE (owner 2026-12-21): what challenges does a lawyer face now that AI is
 * here, and how we built Rayhan to meet each one — inspired by /for-lawyers.
 *   hero → #challenges (the four, at a glance) → one section per challenge:
 *   the problem as its heading, «كيف بنينا ريحان لمواجهته» (`answer`), then
 *   examples as situation → «كيف يحلّها ريحان» steps → the outcome (`note`).
 *   Landing voice (MSA). The ad hooks are no longer shown.
 *
 * Sources, in the marketing repo (the question asked and the answer's cited
 * sources for each example):
 *   marketing_content/X/ads/flights/2026-10-07_wal_k9.json   the 18 ad texts
 *   marketing_content/X/videos/v8_source_clips/data/v8a_tasattur.js, v8b_litigation.js
 *   marketing_content/X/videos/v10_chat_vs_source/data/v10a_contractor_delay.js
 *   marketing_content/X/videos/v11_hook_clips/data/v11b_*.js, v11d_*.js
 *   marketing_content/X/videos/v12_decisive_article/data/v12a/b/c_*.js
 *   marketing_content/X/videos/v13_new_sector/data/v13a_property.js, v13b_contractor.js
 *
 * EVERY AD LANDS ON AN ANCHOR — never rename one without the campaign:
 *   K1 #travel-ban · K2 #loan-witnesses · K3 #company-conversion ·
 *   R3a R3b K4 #penalty-clause · L4 K5 #precedents (since 2026-12-21 the
 *   second challenge's section, not a card) · L1a L1b #lease-defects ·
 *   C1a #verify-party · S1a S1b S2 #property · S3a S3b #contractor-classification ·
 *   W1a W1b #labor-tasattur
 * (R1a/b, R2a/b and R4 were retired 2026-10-07: their hooks were not in the videos.)
 *
 * CLAIMS — re-checked 2026-12-21 against articles_v2 and the clips' sources:
 *   - Lines about general AI tools are hedged («قد…»), as on /vs-chatgpt. No
 *     «بلا هلوسة» / «لا يخترع»; only an ARTICLE citation opens its own text
 *     («حين يستشهد بمادة»), never «كل مصدر يفتح نصه».
 *   - The privacy answer restates /for-lawyers, which restates /privacy and
 *     /masking: change those first.
 *   - Quotes in «» inside a step are verbatim (digits in Latin, the app's lint
 *     rule): لائحة المحاكم التجارية م113, نظام الإثبات م66, نظام الشركات
 *     م220/3 (V12, 2026-10-03), نظام المعاملات المدنية م421, نظام تصنيف
 *     المقاولين م15, نظام العمل م39, the 1441هـ ruling. م179 and م16 (تصنيف
 *     المقاولين: «يجوز التظلم… أمام المحكمة الإدارية») are paraphrased.
 *   - Quotes after «تسأل ريحان:» are the questions of the answers the clips
 *     came from, lightly reworded for a lawyer; they are examples, not logs.
 *   - The 753,000 ruling: case 4571271397 (التجارية ببريدة، 1446هـ), as V12b.
 *   - Lease: «no rent after the termination» is the 1444هـ ruling's outcome,
 *     NOT م421 (which gives «طلب فسخ العقد أو إنقاص الأجرة» only).
 *   - Penalty clause: NO ruling is named. The V10 source (a blog_posts token)
 *     404s now and its case summary was never checked against the case.
 *   - Property: no article-level rules. V13a's notes show the Makkah/Madinah
 *     rule has exceptions (companies under م3/1); the card names the topics only.
 *   - Labour: no fine amount. The 20,000 came from a support-labour table.
 *   - No writer promise: الكاتب is paid plans only («تبدأ مذكرتك من أسانيدها»).
 *   - Time: «في دقائق» only (deep search median ~4 min).
 *   - Links: published articles (public, approved, 200 on 2026-12-21) or the
 *     library. The three blog_posts tokens of V10a / V13a / V13b 404 now.
 *
 * COUNTS — live production rows on 2026-12-21, rounded DOWN: regulations_v2
 * 3,982 → «+3,900» (all of them, so no «سارية»: 2,940 are in force; their
 * status shows as سارٍ / معدَّل / ملغى) in 38 sectors (distinct
 * regulations_v2.sectors) · searchable judgments (distinct
 * case_topics.case_id) 37,138 → «+37,000» · circulars 1,844 → «+1,800».
 * Never: «يغنيك عن المحامي», «استشارة قانونية», guarantees, prices, the
 * trial's length.
 */

const HERO_COUNTS: readonly HeroCount[] = [
  { value: "+3,900", label: "نظام ولائحة" },
  { value: "+37,000", label: "حكم قضائي" },
  { value: "+1,800", label: "تعميم رسمي" },
];

const COMMERCIAL_JUDGMENTS = { kind: "judgments", name: "أحكام المحكمة التجارية" } as const;

const BUILT = "كيف بنينا ريحان لمواجهته";
const EXAMPLES = "أمثلة من قضايا المحامين";
const SITUATION = "الموقف";
const SOLVES = "كيف يحلّها ريحان";

const ask = (text: string): SolutionStep => ({ lead: "تسأل ريحان:", text });
const fromLaw = (text: string): SolutionStep => ({ lead: "من النظام:", text });
const fromRulings = (text: string): SolutionStep => ({ lead: "من الأحكام:", text });
const fromServices = (text: string): SolutionStep => ({ lead: "من الخدمات الحكومية:", text });

// ---------------------------------------------------------------------------
// The four challenges, at a glance (#challenges) — each tile links to its
// section below.
// ---------------------------------------------------------------------------

interface Challenge {
  id: string;
  ordinal: string;
  title: string;
  /** What we built, in one line. */
  built: string;
}

const CHALLENGES: readonly Challenge[] = [
  {
    id: "challenge-sources",
    ordinal: "التحدي الأول",
    title: "إجابة واثقة… بلا مصدر",
    built: "كل نقطة في جوابه بمصدرها، وحين يستشهد بمادة يفتح لك نصها.",
  },
  {
    id: "precedents",
    ordinal: "التحدي الثاني",
    title: "موكل ينتظر، وسوابق بعشرات الآلاف",
    built: "يبحث في أكثر من 37 ألف حكم قضائي، ويعود إليك في دقائق.",
  },
  {
    id: "challenge-new-laws",
    ordinal: "التحدي الثالث",
    title: "أنظمة جديدة، وقطاعات لم تعمل فيها",
    built: "أكثر من 3,900 نظام ولائحة في 38 قطاعاً، بحالة كل نظام.",
  },
  {
    id: "challenge-privacy",
    ordinal: "التحدي الرابع",
    title: "بيانات موكلك في أداة عامة",
    built: "«وضع السرية» مفعّل افتراضياً، ولا ندرّب النماذج على محتواك.",
  },
];

// ---------------------------------------------------------------------------
// Challenge 1 — a confident answer without a source. K1–K4, R3.
// ---------------------------------------------------------------------------

const SOURCES_ANSWER: SectionAnswer = {
  label: BUILT,
  body: "ريحان يجيب من نصوص الأنظمة وأحكام المحاكم نفسها، وكل نقطة في جوابه مرقّمة بمصدرها. وحين يستشهد بمادة، تضغط رقمها فيفتح لك نصها كما هو في النظام، فتتحقق بنفسك قبل أن تبني عليها.",
  links: [{ label: "ريحان مقابل ChatGPT", href: "/vs-chatgpt" }],
};

const SOURCES_CARDS: readonly CampaignCard[] = [
  {
    id: "penalty-clause",
    hookLabel: SITUATION,
    hook: "عقد مقاولة فيه تعويض 200 ألف ريال عن التأخير، والمقاول تأخر سنة. وموكلك سأل أداة ذكاء اصطناعي، فخرج مقتنعاً أن دعواه مضمونة.",
    solution: {
      label: SOLVES,
      steps: [
        ask("«المقاول تأخر سنة، والعقد ينص على تعويض 200 ألف عن التأخير. هل الحكم به مضمون؟»"),
        fromLaw(
          "نظام المعاملات المدنية (المادة 179): لا يكون التعويض الاتفاقي مستحقاً إذا أثبت المدين أن الدائن لم يلحقه أي ضرر، وللمحكمة بطلب المدين أن تنقصه إذا كان مبالغاً فيه أو نُفّذ جزء من الالتزام.",
        ),
        fromRulings(
          "يبحث في أحكام المحكمة التجارية عن دعاوى تعويض اتفاقي تشبه دعوى موكلك، له وعليه.",
        ),
      ],
    },
    note: "فالشرط المكتوب وحده لا يضمن الحكم به، وتستعد لدفوع المقاول قبل الجلسة.",
    chips: [...laws("نظام المعاملات المدنية"), COMMERCIAL_JUDGMENTS],
    link: { label: "اقرأ نظام المعاملات المدنية", href: "/regulations/نظام-المعاملات-المدنية" },
  },
  {
    id: "loan-witnesses",
    hookLabel: SITUATION,
    hook: "موكلك أقرض شخصاً مليون ريال بلا عقد مكتوب، وكل ما لديه شهود.",
    solution: {
      label: SOLVES,
      steps: [
        ask("«هل تكفي شهادة الشهود لإثبات قرض مليون ريال؟»"),
        fromLaw(
          "نظام الإثبات (المادة 66): كل تصرف تزيد قيمته على مائة ألف ريال يجب أن يثبت بالكتابة، و«لا تقبل شهادة الشهود» في إثباته ما لم يوجد اتفاق أو نص يقضي بغير ذلك.",
        ),
      ],
    },
    note: "فتعرف قبل رفع الدعوى أن الشهود وحدهم لا يثبتون القرض، وتبحث بأي دليل تثبته.",
    chips: laws("نظام الإثبات"),
    link: {
      label: "اقرأ: تقادم الديون وإثباتها",
      href: "/blog/تقادم-الديون-وإثباتها-دون-توثيق-في-النظام-السعودي",
    },
  },
  {
    id: "travel-ban",
    hookLabel: SITUATION,
    hook: "موكلك يطالب خصمه بمليون ريال أمام المحكمة التجارية، ويريد منعه من السفر.",
    solution: {
      label: SOLVES,
      steps: [
        ask("«ما شروط طلب منع السفر في المحكمة التجارية؟»"),
        fromLaw(
          "اللائحة التنفيذية لنظام المحاكم التجارية (المادة 113): يرافق الطلب «ضمان نقدي لا يقل عن 2٪ من قيمة المطالبة الأصلية»، أي 20,000 ريال على الأقل في مطالبة بمليون.",
        ),
        fromRulings(
          "رفضت المحكمة التجارية طلب منع سفر لعدم استيفاء الشروط، وخاصة عدم تقديم الضمان المالي المطلوب.",
        ),
      ],
    },
    note: "فتُرفق الضمان بالطلب من البداية، قبل أن يُرد بسببه.",
    chips: [...laws("اللائحة التنفيذية لنظام المحاكم التجارية"), COMMERCIAL_JUDGMENTS],
    link: {
      label: "اقرأ: منع السفر، شروطه والتعويض عنه",
      href: "/blog/saudi-travel-ban-nature-conditions-compensation",
    },
  },
  {
    id: "company-conversion",
    hookLabel: SITUATION,
    hook: "لموكلك دين توريد قديم بـ753 ألف ريال على مؤسسة فردية تحوّلت إلى شركة، وصاحبها يقول: الدين على الشركة.",
    solution: {
      label: SOLVES,
      steps: [
        ask("«هل تنتقل ديون المؤسسة الفردية القديمة إلى الشركة بعد تحويلها؟»"),
        fromLaw(
          "نظام الشركات (المادة 220): تأسيس الشركة من أصول المؤسسة الفردية لا يبرئ ذمة صاحبها من ديونها السابقة «إلا إذا قبل الدائنون ذلك صراحة».",
        ),
        fromRulings(
          "ألزمت المحكمة التجارية ببريدة (1446هـ) المالك شخصياً بدفع 753,000 ريال، لعدم إثباته موافقة الدائنة على تحوّل الدين إلى الشركة.",
        ),
      ],
    },
    note: "فتطالب صاحب المؤسسة شخصياً، ما لم يثبت أن موكلك قبل نقل الدين صراحة.",
    chips: [...laws("نظام الشركات"), COMMERCIAL_JUDGMENTS],
    link: {
      label: "اقرأ: اتحاد الذمة بين المؤسسة الفردية ومالكها",
      href: "/blog/المؤسسة-الفردية-ومالكها-ذمة-واحدة-في-النظام-السعودي-وسبل-تحرير-الأصول-من-الحجوزات-الشخصية",
    },
  },
];

// ---------------------------------------------------------------------------
// Challenge 2 — the client waits, and the precedents run to tens of
// thousands. The section is #precedents (L4/K5); L1, C1.
// ---------------------------------------------------------------------------

const PRECEDENTS_ANSWER: SectionAnswer = {
  label: BUILT,
  body: "تكتب وقائع قضيتك كما هي، فيبحث ريحان في أكثر من 37 ألف حكم قضائي ومعها الأنظمة واللوائح، ويضع لك الأقرب إلى قضيتك، لك وعليك، كلٌّ بمصدره، في دقائق.",
  links: [
    { label: "كيف يعمل البحث العميق", href: "/learn/deep-search" },
    { label: "تصفّح الأحكام", href: "/judgments" },
  ],
};

const PRECEDENTS_CARDS: readonly CampaignCard[] = [
  {
    id: "lease-defects",
    hookLabel: SITUATION,
    hook: "موكلك استأجر معدات وجدها غير صالحة، ويريد فسخ العقد دون باقي الأجرة. والمذكرة مطلوبة غداً.",
    solution: {
      label: SOLVES,
      steps: [
        ask(
          "«ما حقوق المستأجر إذا وُجدت عيوب في العين المؤجرة، وهل يحق له الفسخ دون التزام بالأجرة المتبقية؟»",
        ),
        fromLaw(
          "نظام المعاملات المدنية (المادة 421): إذا أصبح المأجور في حال تنقص من الانتفاع الذي أُجّر من أجله، ولم يكن ذلك بسبب المستأجر، «جاز له طلب فسخ العقد أو إنقاص الأجرة».",
        ),
        fromRulings(
          "فسخت المحكمة التجارية عقد إيجار معدات نجارة غير صالحة دون أن تُلزم المستأجر بأجرة متبقية، ورفضت دعوى فسخ لم يقدّم فيها المستأجر بيّنة على عطل حقيقي.",
        ),
      ],
    },
    note: "فتبدأ مذكرتك من أسانيدها، وتعرف أن عليك إثبات العيب نفسه.",
    chips: [...laws("نظام المعاملات المدنية"), COMMERCIAL_JUDGMENTS],
    link: {
      label: "اقرأ: عيوب العين المؤجرة ومتى يحق الفسخ",
      href: "/blog/saudi-tenant-rights-defects-termination-rent",
    },
  },
  {
    id: "verify-party",
    hookLabel: SITUATION,
    hook: "موكلك على وشك أن يوقّع عقداً مع مؤسسة، ولا يعرف هل يملك من سيوقّع عنها الصفة.",
    solution: {
      label: SOLVES,
      steps: [
        ask("«كيف أتحقق من وجود دعاوى قضائية على جهة قبل التعاقد معها؟»"),
        fromRulings(
          "علّلت المحكمة التجارية (1441هـ) بأن «الصفة ركن لصحة العقد، وأن المدعي مسؤول عن التحقق من صفة وصلاحية من تعاقد معه».",
        ),
        fromServices(
          "تتيح وزارة التجارة الاستعلام عن بيانات السجل التجاري لأي منشأة باسمها أو رقمها.",
        ),
      ],
    },
    note: "فيتحقق موكلك من الصفة قبل التوقيع، لا بعد النزاع.",
    chips: [COMMERCIAL_JUDGMENTS, { kind: "service", name: "الاستعلام عن السجل التجاري · وزارة التجارة" }],
    link: {
      label: "اقرأ: التحقق من الوضع القضائي للشركات",
      href: "/blog/verify-company-litigation-status-saudi-arabia",
    },
  },
];

// ---------------------------------------------------------------------------
// Challenge 3 — new laws, sectors you have not worked in. S1/S2, S3, W1.
// ---------------------------------------------------------------------------

const NEW_LAWS_ANSWER: SectionAnswer = {
  label: BUILT,
  body: "مكتبة ريحان فيها أكثر من 3,900 نظام ولائحة في 38 قطاعاً، بموادها كاملة وحالة كل نظام: سارٍ أو معدَّل أو ملغى. فتعرف النص النافذ من غيره، وتجيب موكلك في قطاعه هو.",
  links: [
    { label: "ما الذي تغيّر في نظام التنفيذ الجديد؟", href: "/learn/execution-law" },
    { label: "تصفّح الأنظمة واللوائح", href: "/regulations" },
  ],
};

const NEW_LAWS_CARDS: readonly CampaignCard[] = [
  {
    id: "property",
    hookLabel: SITUATION,
    hook: "موكلك مقيم أو مستثمر غير سعودي، ويسألك: هل أستطيع الآن أن أتملك عقاراً في السعودية؟",
    solution: {
      label: SOLVES,
      steps: [
        {
          lead: "تخبر ريحان:",
          text: "بحالة موكلك بعينها، فرداً مقيماً أو شركة أو مستثمراً، وأين يريد أن يتملك.",
        },
        fromLaw(
          "نظام تملك غير السعوديين للعقار نفسه، مادةً مادة: من يحق له التملك، وأين، وبأي شروط، وعقوبة المخالفة.",
        ),
      ],
    },
    note: "فتجيب موكلك من نص النظام، لا مما يُتداول عنه.",
    chips: laws("نظام تملك غير السعوديين للعقار"),
    link: {
      label: "اقرأ: الفئات المسموح لها والمناطق والعقوبات",
      href: "/blog/saudi-property-ownership-non-saudis-rules",
    },
  },
  {
    id: "contractor-classification",
    hookLabel: SITUATION,
    hook: "موكلك مقاول خالف نظام التصنيف، ويسألك: ما العقوبة التي تنتظرني؟ وهل أستطيع الاعتراض؟",
    solution: {
      label: SOLVES,
      steps: [
        ask("«ما عقوبات مخالفة نظام تصنيف المقاولين، وأين يُعترض على قرار اللجنة؟»"),
        fromLaw(
          "نظام تصنيف المقاولين (المادة 15): من العقوبات «إيقاف التصنيف، والمنع من تجديده لمدة لا تزيد على (خمس) سنوات». والمادة 16: يجوز التظلم من قرار اللجنة أمام المحكمة الإدارية.",
        ),
      ],
    },
    note: "فتردّ على موكلك من نص النظام، بدل «أرجع لك».",
    chips: laws("نظام تصنيف المقاولين"),
    link: { label: "اقرأ النظام في المكتبة", href: "/regulations/نظام-تصنيف-المقاولين" },
  },
  {
    id: "labor-tasattur",
    hookLabel: SITUATION,
    hook: "موكلك شغّل عمالاً على كفالة غيره دون نقل خدماتهم، ويخشى تهمة التستر.",
    solution: {
      label: SOLVES,
      steps: [
        ask("«هل تشغيل عمال دون نقل كفالة يعتبر تستراً؟»"),
        fromLaw(
          "نظام العمل (المادة 39): «لا يجوز لصاحب العمل توظيف عامل غيره»، ومخالفته مخالفة عمالية تعرّض صاحب العمل للغرامة.",
        ),
        {
          lead: "والفرق:",
          text: "لا تصير المخالفة تستراً إلا إذا ثبت أن العامل يعمل لحسابه الخاص.",
        },
      ],
    },
    note: "فتعرف هل يواجه موكلك غرامة عمالية أم تهمة تستر، قبل أن تبني دفاعه.",
    chips: laws("نظام العمل", "اللائحة التنفيذية لنظام العمل"),
    link: {
      label: "اقرأ: مخالفة عمالية لا تستر تجاري",
      href: "/blog/تشغيل-العمال-دون-نقل-الخدمات-ليس-تسترا-تجاريا-لكنه-مخالفة-عمالية-مستقلة",
    },
  },
];

// ---------------------------------------------------------------------------
// Challenge 4 — your client's data in a general tool. No examples: the
// answer restates /for-lawyers (→ /privacy, /masking).
// ---------------------------------------------------------------------------

const PRIVACY_ANSWER: SectionAnswer = {
  label: BUILT,
  body: "لا نستخدم محتواك المُدخَل لتدريب نماذج ذكاء اصطناعي عامة أو لمصلحة الغير، ولا نُتيحه لهذا الغرض دون موافقتك الصريحة. و«وضع السرية» مفعّل افتراضياً: يستبدل أرقام الهوية والجوال والآيبان والبريد بأرقام بديلة قبل أي معالجة خارجية، ثم يعيد الأصل في إجابتك.",
  links: [
    { label: "كيف نحمي بياناتك", href: "/learn/data-protection" },
    { label: "تقنيع المعرّفات", href: "/masking" },
  ],
};

function ChallengesOverview() {
  return (
    <section id="challenges" className="scroll-mt-20">
      <div className="mx-auto max-w-6xl px-4 py-16 sm:py-20">
        <SectionHeading eyebrow="المحامي والذكاء الاصطناعي" title="لن يحلّ محلّك، لكنه غيّر عملك">
          <p>
            ريحان لا يترافع، ولا يوقّع مذكرة، ولا يتحمّل مسؤولية مهنية أمام موكل أو محكمة: الرأي
            رأيك، والتوقيع توقيعك. لكن الذكاء الاصطناعي جاء بأربعة تحديات للمحامي، بنينا ريحان
            لمواجهتها.
          </p>
        </SectionHeading>

        <ol className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {CHALLENGES.map((c) => (
            <li key={c.id}>
              <a
                href={`#${c.id}`}
                className="flex h-full flex-col rounded-2xl border border-border bg-card p-6 shadow-sm transition-colors hover:border-primary/50"
              >
                <span className="text-xs font-semibold text-primary">{c.ordinal}</span>
                <span className="mt-2 text-lg font-bold leading-8 text-foreground lg:min-h-16">
                  {c.title}
                </span>
                <span className="mt-3 flex-1 border-t border-border pt-3 text-sm leading-7 text-muted-foreground">
                  <span className="font-semibold text-foreground">ريحان: </span>
                  {c.built}
                </span>
                <span className="mt-4 inline-flex items-center gap-1 text-sm font-semibold text-primary">
                  التفاصيل والأمثلة
                  <ArrowLeft aria-hidden="true" className="h-4 w-4" />
                </span>
              </a>
            </li>
          ))}
        </ol>

        <p className="mt-8 text-center text-sm text-muted-foreground">
          <Link
            href="/for-lawyers"
            className="font-semibold text-primary underline-offset-4 hover:underline"
          >
            هل يأخذ ريحان وظيفتي؟ اقرأ «ريحان للقانونيين»
          </Link>
        </p>
      </div>
    </section>
  );
}

export function LawyerCasesView() {
  return (
    <main>
      <CampaignHero
        badge="للمحامي"
        title="تحديات المحامي في زمن الذكاء الاصطناعي، وكيف بنينا ريحان لمواجهتها"
        opening={
          <>
            الذكاء الاصطناعي غيّر ما ينتظره منك موكلك.{" "}
            <span className="text-primary">وبنينا ريحان لهذا.</span>
          </>
        }
        sub="أربعة تحديات يواجهها المحامي اليوم، وما بنيناه في ريحان لكل منها، مع أمثلة من أجوبته، كل نقطة فيها بمصدرها."
        buttons={[{ label: "التحديات الأربعة", href: "#challenges" }]}
        counts={HERO_COUNTS}
      />

      <ChallengesOverview />

      <CardsSection
        id="challenge-sources"
        eyebrow="التحدي الأول"
        title="إجابة واثقة… بلا مصدر"
        intro="أدوات الذكاء الاصطناعي العامة تجيب بثقة، وقد تذكر مادة برقم أو نص غير صحيح، أو حكماً لا تجده. وموكلك قد يأتيك بجوابها مقتنعاً. والمسؤولية أمام المحكمة عليك أنت، لا على الأداة."
        answer={SOURCES_ANSWER}
        cardsLabel={EXAMPLES}
        cards={SOURCES_CARDS}
        muted
      />

      <CardsSection
        id="precedents"
        eyebrow="التحدي الثاني"
        title="موكل ينتظر، وسوابق بعشرات الآلاف"
        intro="اعتاد موكلك أن يسأل فيُجاب في لحظتها، وينتظر منك ردّاً سريعاً. لكن السابقة التي تسند دفعك بين عشرات الآلاف من الأحكام، والبحث فيها يدوياً يأخذ ساعات."
        answer={PRECEDENTS_ANSWER}
        cardsLabel={EXAMPLES}
        cards={PRECEDENTS_CARDS}
      />

      <CardsSection
        id="challenge-new-laws"
        eyebrow="التحدي الثالث"
        title="أنظمة جديدة، وقطاعات لم تعمل فيها"
        intro="الأنظمة السعودية تتجدد في كل قطاع في وقت واحد، والأداة العامة قد تجيبك من نص قديم دون أن تنبّهك. وموكلك يسألك عن قطاع لم تعمل فيه من قبل، وينتظر ردّك."
        answer={NEW_LAWS_ANSWER}
        cardsLabel={EXAMPLES}
        cards={NEW_LAWS_CARDS}
        columns={3}
        muted
      />

      <CardsSection
        id="challenge-privacy"
        eyebrow="التحدي الرابع"
        title="بيانات موكلك في أداة عامة"
        intro="تفاصيل قضية موكلك أمانة عندك. وحين تلصقها في أداة عامة، قد لا تعرف أين تُحفظ، ولا هل تُستخدم في تدريب النماذج."
        answer={PRIVACY_ANSWER}
        cards={[]}
      />

      <HowSection field="الأنظمة والأحكام" muted />
      <ComprehensiveSection />
      <ClosingSection headline="قضيتك القادمة: ابدأها بسؤال" muted />
    </main>
  );
}
