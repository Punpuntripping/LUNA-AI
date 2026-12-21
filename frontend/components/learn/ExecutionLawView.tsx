import Link from "next/link";
import { ArrowLeft, ArrowUpLeft } from "lucide-react";
import {
  CampaignHero,
  CardsSection,
  ClosingSection,
  ComprehensiveSection,
  HowSection,
  SectionHeading,
  type CampaignCard,
  type CompareSide,
  type HeroCount,
} from "@/components/learn/campaign/CampaignBlocks";

/**
 * «نظام التنفيذ الجديد: ما الذي تغيّر؟» — the landing page of the X campaign
 * x2604t (the V16 «قبل / بعد» clips, 2026-11-03), /learn/execution-law. Same
 * blocks as /learn/commercial-disputes. Sources, in the marketing repo:
 *   campaigns/2026-11_execution_law_before_after/delivery.md   the 6 posts +
 *     «What each video shows» (with a "don't say" column per clip)
 *   marketing_content/X/videos/v16_before_after/data/v16*.js   the texts
 *
 * TEXTS ARE VERBATIM from the official sources (chunks_v2, checked 2026-11-03
 * by the V16 build): «…» at every cut. Digits are Latin (the app never
 * renders Arabic-Indic ones, lint rule): the words are the source's. An absence
 * (the old law is silent) is a `note` in our words, never a quote. Old side:
 * nothing highlighted (a highlight there would read as "this ended").
 *
 * EVERY AD LANDS ON AN ANCHOR — never rename one without the campaign:
 *   v16a #travel-ban · v16d #home-entry · v16e #gov-benefits ·
 *   v16f #seizure-overlap · v16c #small-debt · v16b #bank-guarantee ·
 *   the demo post → the top.
 *
 * Never say (delivery.md): that a travel ban can no longer be issued; that
 * the old law let anyone into a home without a judge; that government
 * benefits WERE seizable before; that first-seizer supervision is new in
 * itself or that seizing first gives payment priority; that the old law could
 * not lift a ban at all (it is the ban on travel OUTSIDE the Kingdom); that a
 * bank guarantee was useless before. v16g (voluntary sale) is held back: its
 * hook is false (old لائحة 2/52).
 *
 * Card links go to the comparison articles of 2026-11-03 that are known to be
 * clean. NOT the topic page /blog/nzam-altnfydh: it also lists 6c7af244, which
 * carries an invented claim.
 *
 * COUNTS — live production rows, rounded DOWN: regulations_v2 3,982 → «+3,900»
 * (all of them, so no «سارية»; owner 2026-12-21), judgments and circulars as
 * /vs-chatgpt (2026-12-20).
 * Never: «يغنيك عن المحامي», «استشارة قانونية», guarantees, prices, the
 * trial's length.
 */

const DATE_BEFORE = "قبل 28 أكتوبر 2026";
const DATE_AFTER = "من 28 أكتوبر 2026";

const OLD_LAW = {
  url: "https://www.bog.gov.sa/knowledge-center/JudicialSystems/Pages/JudicalSystemsContent.aspx?SystemTitle=نظام%20التنفيذ&System=Execution",
  host: "bog.gov.sa",
};
const OLD_REG = {
  url: "https://laws.moj.gov.sa/ar/legislation/2KK9IIMLdTfAJnqAEC5WgQ",
  host: "laws.moj.gov.sa",
};
const NEW_LAW = {
  url: "https://www.uqn.gov.sa/decisions-and-regulations/rules-and-regulations/4000869",
  host: "uqn.gov.sa",
};
const NEW_REG = {
  url: "https://www.uqn.gov.sa/decisions-and-regulations/4002158",
  host: "uqn.gov.sa",
};

const NEW_LAW_LIBRARY = "/regulations/نظام-التنفيذ";
const NEW_REG_LIBRARY = "/regulations/اللائحة-التنفيذية-لنظام-التنفيذ";

function before(source: string, doc: { url: string; host: string }, rest: Partial<CompareSide>): CompareSide {
  return { label: DATE_BEFORE, source, ...doc, ...rest };
}

function after(source: string, doc: { url: string; host: string }, rest: Partial<CompareSide>): CompareSide {
  return { label: DATE_AFTER, source, ...doc, ...rest };
}

const CHANGED = "ما تغيّر";
const READ_COMPARISON = "اقرأ المقارنة كاملة";

const HERO_COUNTS: readonly HeroCount[] = [
  { value: "+3,900", label: "نظام ولائحة" },
  { value: "+37,000", label: "حكم قضائي" },
  { value: "+1,800", label: "تعميم رسمي" },
];

// ---------------------------------------------------------------------------
// The lawyer — v16a, v16d, v16e, v16f.
// ---------------------------------------------------------------------------

const LAWYER_CARDS: readonly CampaignCard[] = [
  {
    id: "travel-ban",
    hook: "منع سفر المدين: يصدر حالاً… ولا ينتظر طلبك؟",
    compare: {
      before: before("نظام التنفيذ (القديم) · المادة 46", OLD_LAW, {
        text: "إذا لم ينفذ المدين… خلال خمسة أيام من تاريخ إبلاغه بأمر التنفيذ… عُدَّ مماطلاً، وأمر قاضي التنفيذ حالاً بما يأتي: 1- منع المدين من السفر…",
      }),
      after: after("نظام التنفيذ (الجديد) · المادة 19", NEW_LAW, {
        text: "…تأمر المحكمة بمنع المنفذ ضده من السفر إلى خارج المملكة -بناءً على طلب يقدم من طالب التنفيذ- مدة لا تتجاوز (ثلاث) سنوات… على ألا تتجاوز مدد المنع من السفر إلى خارج المملكة (ست) سنوات.",
        marks: ["-بناءً على طلب يقدم من طالب التنفيذ-", "لا تتجاوز (ثلاث) سنوات", "(ست) سنوات"],
      }),
    },
    bodyLabel: CHANGED,
    body: "لم يعد المنع من السفر إلى خارج المملكة يصدر حالاً مع المماطلة: صار بطلب من طالب التنفيذ، لمدة لا تتجاوز ثلاث سنوات، ولا تتجاوز مدده كلها ست سنوات.",
    link: { label: READ_COMPARISON, href: "/blog/does-judgment-pay-automatically-enforcement-saudi-system" },
  },
  {
    id: "home-entry",
    hook: "دخول مسكن المدين للحجز: كأي عقار… ولا بإذن من المحكمة؟",
    compare: {
      before: before("نظام التنفيذ (القديم) · المادة 36", OLD_LAW, {
        text: "…2- إذا اقتضى تقويم المال المنقول دخول العقار، دخله المقوم، والمأمور بحضور الشرطة، ولقاضي التنفيذ الأمر باستخدام القوة إذا امتنع المدين، أو غاب.",
        note: "ولا تفرّق المادة بين المسكن وغيره من العقار.",
      }),
      after: after("اللائحة التنفيذية (الجديدة) · المادة 29", NEW_REG, {
        text: "مع مراعاة النصوص النظامية ذات الصلة، إذا اقتضى حجز المال دخول عقار، فللقائم بهذا الإجراء دخوله. فإن كان العقار مسكنًا فلا يكون دخوله إلا بإذن من المحكمة.",
        marks: ["فإن كان العقار مسكنًا", "إلا بإذن من المحكمة"],
      }),
    },
    bodyLabel: CHANGED,
    body: "إذا كان العقار مسكناً، فدخوله لتنفيذ الحجز لا يكون إلا بإذن من المحكمة، فاعرف الإذن الذي يحتاجه طلبك قبل أن تقدّمه.",
    link: { label: "اقرأ اللائحة التنفيذية الجديدة", href: NEW_REG_LIBRARY },
  },
  {
    id: "gov-benefits",
    hook: "إعانة موكّلك الحكومية: تنحجز… ولا مستثناة؟",
    compare: {
      before: before("نظام التنفيذ (القديم) · المادة 21", OLD_LAW, {
        text: "لا يجوز الحجز والتنفيذ على ما يأتي: 1- الأموال المملوكة للدولة… 2- الدار التي يسكنها المدين… 3- وسيلة نقل المدين… 4- الأجور والرواتب… 5- ما يلزم المدين لمزاولة مهنته… 6- مستلزمات المدين الشخصية، ويقدر قاضي التنفيذ كفايته.",
        note: "القائمة تنتهي هنا، ولا تذكر الإعانات الحكومية.",
      }),
      after: after("نظام التنفيذ (الجديد) · المادة 26", NEW_LAW, {
        text: "لا يجوز الحجز والتنفيذ على ما يأتي: 1- الأموال العامة… 5- الإعانات الحكومية المقدمة للمنفذ ضده. 6- ما يصدر به قرار من مجلس الوزراء.",
        marks: ["5- الإعانات الحكومية المقدمة للمنفذ ضده."],
      }),
    },
    bodyLabel: CHANGED,
    body: "الإعانات الحكومية صارت بالاسم في قائمة ما لا يجوز الحجز والتنفيذ عليه، ولم تذكرها قائمة المادة 21 في النظام القديم.",
    link: { label: READ_COMPARISON, href: "/blog/what-changed-debtor-assets-seizure-execution-law" },
  },
  {
    id: "seizure-overlap",
    hook: "أسبقية أمر الحجز: أولوية استيفاء… ولا أولوية إشراف؟",
    compare: {
      before: before("نظام التنفيذ (القديم) · المادة 5", OLD_LAW, {
        text: "إذا تعددت الدوائر المختصة بالتنفيذ؛ فيكون لقاضي التنفيذ - الذي قام بأول إجراء تنفيذي - الإشراف على التنفيذ وتوزيع حصيلته…",
        note: "ولم يتناول النظام ولا لائحته الحجز من جهة إدارية.",
      }),
      after: after("نظام التنفيذ (الجديد) · المادة 6", NEW_LAW, {
        text: "…إذا اجتمع حجز تنفيذي من جهتين قضائيتين أو من جهة قضائية مع جهة إدارية… على أموال المنفذ ضده؛ فتعد جميع أمواله محجوزة لمصلحة كافة طلبات التنفيذ، وتختص الجهة القضائية التي أصدرت أمر الحجز أولاً بالإشراف على الحجوزات… وما يتعلق بالبيع وتوزيع الحصيلة…",
        marks: [
          "من جهة قضائية مع جهة إدارية",
          "محجوزة لمصلحة كافة طلبات التنفيذ",
          "الجهة القضائية التي أصدرت أمر الحجز أولاً بالإشراف",
        ],
      }),
    },
    bodyLabel: CHANGED,
    body: "أسبقية الحجز تعطي الإشراف، لا الأولوية في الاستيفاء: أموال المدين كلها محجوزة لمصلحة كل طلبات التنفيذ، ولو اجتمع حجز جهة قضائية مع حجز جهة إدارية، والإشراف على الحجوزات والبيع وتوزيع الحصيلة للجهة القضائية التي حجزت أولاً.",
    link: { label: READ_COMPARISON, href: "/blog/distributing-seized-funds-among-creditors-execution-law" },
  },
];

// ---------------------------------------------------------------------------
// The creditor and the debtor — v16c, v16b.
// ---------------------------------------------------------------------------

const PARTY_CARDS: readonly CampaignCard[] = [
  {
    id: "small-debt",
    hook: "ممنوع من السفر عشان دين صغير؟",
    compare: {
      before: before("اللائحة التنفيذية (القديمة) · الفقرة 2/46", OLD_REG, {
        text: "للدائرة – عند الاقتضاء – الإذن للمدين بالسفر بعد منعه بضمان، أو كفيل غارم، أو إذا ثبت بتقرير طبي حاجته للعلاج خارج المملكة.",
        note: "ولا ذكر فيها للدين اليسير.",
      }),
      after: after("اللائحة التنفيذية (الجديدة) · المادة 19", NEW_REG, {
        text: "1- لغرض تطبيق الفقرة الفرعية (ب) من الفقرة (3) من المادة (التاسعة عشرة) من النظام، يُعَدُّ مجموع الدين أو الديون محل التنفيذ من المبالغ اليسيرة إذا لم تتجاوز قيمة ما لم يُستوفَ منه (خمسين ألف) ريال.",
        marks: ["المبالغ اليسيرة", "قيمة ما لم يُستوفَ منه (خمسين ألف) ريال"],
      }),
    },
    bodyLabel: CHANGED,
    body: "إذا لم يتجاوز الباقي من الدين خمسين ألف ريال فهو من «المبالغ اليسيرة»، والمادة 19 من النظام تعدّها من حالات رفع المنع من السفر إلى خارج المملكة.",
    link: { label: READ_COMPARISON, href: "/blog/does-saudi-travel-ban-cover-domestic-flights" },
  },
  {
    id: "bank-guarantee",
    hook: "يا تسدد الدين كامل… يا تنحجز أموالك؟",
    compare: {
      before: before("نظام التنفيذ (القديم) · المادة 46", OLD_LAW, {
        text: "إذا لم ينفذ المدين… خلال خمسة أيام من تاريخ إبلاغه بأمر التنفيذ… عُدَّ مماطلاً، وأمر قاضي التنفيذ حالاً بما يأتي: … 3- الإفصاح عن أمـوال المدين… وحجزها، والتنفيذ عليها…",
        note: "ولا مهلة فيها لمن يقدّم ضماناً بنكياً.",
      }),
      after: after("نظام التنفيذ (الجديد) · المادة 18", NEW_LAW, {
        text: "إذا مضت (خمسة) أيام عمل من تاريخ إبلاغ المنفذ ضده… ولم ينفذ المنفذ ضده التزامه؛ تبدأ فوراً إجراءات التنفيذ الجبري في الأموال… ما لم يقدم المنفذ ضده ضماناً بنكياً يكفي للوفاء بالحق، فيمهل مدة (عشرة) أيام عمل إضافية.",
        marks: ["ضماناً بنكياً يكفي للوفاء بالحق", "(عشرة) أيام عمل إضافية"],
      }),
    },
    bodyLabel: CHANGED,
    body: "بين السداد الكامل والحجز خيار ثالث: ضمان بنكي يكفي للوفاء بالحق يمنحك عشرة أيام عمل إضافية قبل أن تبدأ إجراءات التنفيذ الجبري في أموالك.",
    link: { label: READ_COMPARISON, href: "/blog/does-judgment-pay-automatically-enforcement-saudi-system" },
  },
];

// ---------------------------------------------------------------------------
// The four texts, with their official pages.
// ---------------------------------------------------------------------------

const TEXTS: readonly {
  title: string;
  status: string;
  current: boolean;
  docs: readonly { name: string; url: string; host: string; library?: string }[];
}[] = [
  {
    title: "النصان الجديدان",
    status: "نافذان منذ 28 أكتوبر 2026",
    current: true,
    docs: [
      { name: "نظام التنفيذ", ...NEW_LAW, library: NEW_LAW_LIBRARY },
      { name: "اللائحة التنفيذية لنظام التنفيذ", ...NEW_REG, library: NEW_REG_LIBRARY },
    ],
  },
  {
    title: "النصان القديمان",
    status: "حلّ محلهما النصان الجديدان",
    current: false,
    docs: [
      { name: "نظام التنفيذ (القديم)", ...OLD_LAW },
      { name: "اللائحة التنفيذية لنظام التنفيذ (القديمة)", ...OLD_REG },
    ],
  },
];

function TextsSection() {
  return (
    <section id="texts" className="scroll-mt-20 border-y border-border bg-muted/20">
      <div className="mx-auto max-w-4xl px-4 py-16 sm:py-20">
        <SectionHeading title="النصوص الأربعة، من مصادرها">
          <p>كل نص في هذه الصفحة منقول كما ورد في مصدره الرسمي.</p>
        </SectionHeading>
        <div className="mt-10 grid gap-4 sm:grid-cols-2">
          {TEXTS.map((group) => (
            <div
              key={group.title}
              className={
                group.current
                  ? "rounded-2xl border border-primary/30 bg-card p-6 shadow-sm"
                  : "rounded-2xl border border-border bg-card p-6 shadow-sm"
              }
            >
              <h3 className="text-base font-bold text-foreground">{group.title}</h3>
              <p className="mt-1 text-xs text-muted-foreground">{group.status}</p>
              <ul className="mt-4 flex flex-col gap-4">
                {group.docs.map((doc) => (
                  <li key={doc.name}>
                    <p className="text-sm font-semibold text-foreground">{doc.name}</p>
                    <div className="mt-1 flex flex-wrap items-baseline gap-x-4 gap-y-1">
                      <a
                        href={doc.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground underline-offset-4 hover:text-primary hover:underline"
                      >
                        المصدر: {doc.host}
                        <ArrowUpLeft aria-hidden="true" className="h-3.5 w-3.5" />
                      </a>
                      {doc.library && (
                        <Link
                          href={doc.library}
                          className="inline-flex items-center gap-1 text-xs font-semibold text-primary underline-offset-4 hover:underline"
                        >
                          اقرأه في المكتبة، مادةً مادة
                          <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />
                        </Link>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

export function ExecutionLawView() {
  return (
    <main>
      <CampaignHero
        badge="نظام التنفيذ الجديد"
        title="نظام التنفيذ الجديد: ما الذي تغيّر؟"
        opening={
          <>
            محامٍ تتابع ملفات التنفيذ؟ أو دائن أو مدين في طلب تنفيذ؟{" "}
            <span className="text-primary">ريحان لك.</span>
          </>
        }
        sub="نظام التنفيذ الجديد ولائحته التنفيذية نافذان منذ 28 أكتوبر 2026. هنا ست قواعد تغيّرت، النص القديم مقابل الجديد، وكل نص بمصدره الرسمي. واسأل ريحان عن ملفك: يجيبك من النظام ولائحته ومن أحكام المحاكم، وكل نقطة في جوابه بمصدرها."
        buttons={[
          { label: "أنا محامٍ", href: "#lawyers" },
          { label: "دائن أو مدين", href: "#parties" },
        ]}
        counts={HERO_COUNTS}
      />

      <CardsSection
        id="lawyers"
        eyebrow="أنا محامٍ"
        title="للمحامي في ملفات التنفيذ"
        intro="أربع قواعد تغيّرت فيما تطلبه وفيما تحتج به: النص القديم، والنص الجديد، وما تغيّر."
        cards={LAWYER_CARDS}
        muted
      />

      <CardsSection
        id="parties"
        eyebrow="دائن أو مدين"
        title="للدائن والمدين"
        intro="إن كنت طرفاً في طلب تنفيذ، فهاتان قاعدتان تمسّانك مباشرة."
        cards={PARTY_CARDS}
      />

      <TextsSection />
      <HowSection field="نظام التنفيذ" />
      <ComprehensiveSection muted />
      <ClosingSection headline="محامياً كنت أو طرفاً في طلب تنفيذ: ابدأ بسؤالك" />
    </main>
  );
}
