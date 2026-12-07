import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import Link from "next/link";
import {
  ArrowLeft,
  Building2,
  Clock,
  Coins,
  Gavel,
  Landmark,
  Layers,
  Megaphone,
  Scale,
} from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { SearchReplay, type ReplayScript } from "@/components/learn/SearchReplay";
import { cn } from "@/lib/utils";

/**
 * «البحث العميق» — the deep-search page in «عن ريحان» › «تعرّف على ريحان»
 * (/learn/deep-search), beside «البحث الشامل». Owner picks 2026-12-07: an
 * animated replay of a real run on top (SearchReplay, `DEEP_REPLAY`), then the five
 * sources, then that run's real result, then time + cost.
 *
 * SOURCE COUNTS — live production rows on 2026-12-07, rounded DOWN:
 *   regulations_v2 3,982 → «+3,900» · articles_v2 52,811 → «+52,000»
 *   cases searchable (distinct case_topics.case_id) 36,269 → «+36,000»
 *   circulars 1,844 → «+1,800» · services 4,985 → «+4,900», 167 providers
 *   official_principles 2,304 → «+2,300» (المحكمة العليا، مجلس القضاء الأعلى،
 *   الهيئة القضائية العليا)
 * Re-count before changing a digit; never round up.
 *
 * THE EXAMPLE — copied, never written: the campaign video's run (v18b),
 * conversation d871e55a on the owner's showcase account, item b9bf95a1
 * («سحب البنك سيارة الموكلي بعد دفع 100 ألف أقساط»), 2026-11-22. 55 sources on
 * the card, 20 cited (18 regulations-side, 2 government services), 02:02 on the
 * card. The excerpt is the item's own text, trimmed; `[n]` are its own numbers;
 * the reference titles are the cited rows' titles.
 *
 * TIME + COST — the app's own words, so the pages never disagree: the deep
 * search card's note («قد يستغرق من 3 إلى 5 دقائق», DeepSearchProgress
 * DEEP_NOTE_BODY) and the usage-limits band «5–10 نقاط» (UsageLimitsView, also
 * on /learn/comprehensive-search).
 *
 * Reader-facing words only — no model or vendor names, no internal component
 * names; the four verbs are the ones the public video already uses.
 */

interface Source {
  icon: LucideIcon;
  /** The reference panel's colour for this kind (ReferencePanel DOMAIN_META). */
  tint: string;
  name: string;
  count: string;
  unit: string;
  body: string;
  /** The library page for this source, when there is one. */
  href?: string;
}

const SOURCES: readonly Source[] = [
  {
    icon: Scale,
    tint: "text-sky-600 dark:text-sky-400",
    name: "الأنظمة واللوائح",
    count: "+3,900",
    unit: "نظام ولائحة ودليل تنظيمي",
    body: "الأنظمة ولوائحها التنفيذية والأدلة التنظيمية، مفهرسة مادةً مادة — أكثر من 52,000 مادة.",
    href: "/regulations",
  },
  {
    icon: Gavel,
    tint: "text-amber-600 dark:text-amber-400",
    name: "الأحكام القضائية",
    count: "+36,000",
    unit: "حكم",
    body: "أحكام منشورة من المحاكم واللجان القضائية، ليجد السوابق الأقرب إلى واقعتك.",
    href: "/judgments",
  },
  {
    icon: Megaphone,
    tint: "text-violet-600 dark:text-violet-400",
    name: "التعاميم",
    count: "+1,800",
    unit: "تعميم",
    body: "التعاميم الرسمية من الجهات الحكومية، وفيها كيف تُطبَّق الأنظمة في الواقع.",
    href: "/circulars",
  },
  {
    icon: Building2,
    tint: "text-emerald-600 dark:text-emerald-400",
    name: "دليل الخدمات الحكومية",
    count: "+4,900",
    unit: "خدمة من 167 جهة",
    body: "خطوات الخدمة وشروطها ومستنداتها، لتعرف كيف تنفّذ ما يقرره النظام.",
    href: "/compliance",
  },
  {
    icon: Landmark,
    tint: "text-rose-600 dark:text-rose-400",
    name: "المبادئ القضائية",
    count: "+2,300",
    unit: "مبدأ قضائي",
    body: "المبادئ التي قررتها المحكمة العليا ومجلس القضاء الأعلى والهيئة القضائية العليا.",
  },
] as const;

// ---------------------------------------------------------------------------
// The hero replay — the same run, as its card showed it. Every second is the
// card's own, read from its DOM every tick (marketing/…/v18b_deep_search_scroll
// /shots/live/live.json): planning 00:00–00:03 · searching 00:03–00:17 ·
// evaluating 00:17–00:28 («55 مصدرًا» from 00:26) · writing the answer
// 00:28–01:40 · showing it 01:40–02:02. The header lines are the card's own.
// The four verbs are the campaign video's (v18b).
// ---------------------------------------------------------------------------

const DEEP_REPLAY: ReplayScript = {
  title: "بحث عميق",
  question: "تم سحب سيارة موكلي من البنك وهو دافع 100 ألف أقساط، ما حقوقه؟",
  marks: [
    [0, 0],
    [3, 1600],
    [17, 4400],
    [28, 7000],
    [100, 11000],
    [122, 12600],
  ],
  details: [
    [0, "تحليل السؤال…"],
    [3, "صياغة استعلامات البحث…"],
    [10, "البحث في المصادر…"],
    [17, "مطابقة النتائج بالأسئلة…"],
    [26, "استبعاد غير المتصل…"],
    [28, "ربط الأحكام بالمصادر…"],
    [50, "صياغة الإجابة…"],
    [75, "توثيق المراجع…"],
    [100, "تلخيص الإجابة للمحادثة"],
  ],
  extras: [[26, "55 مصدرًا"]],
  rows: [
    { label: "يخطّط", from: 0, to: 3 },
    { label: "يبحث في الأنظمة والسوابق", from: 3, to: 17 },
    { label: "يفلتر", from: 17, to: 28 },
    { label: "يكتب", from: 28, to: 122 },
  ],
  srText:
    "إعادة لبحث عميق حقيقي: يخطّط، ثم يبحث في الأنظمة والسوابق، ثم يفلتر، ثم يكتب — اكتمل في دقيقتين وثانيتين، ووجد 55 مصدرًا.",
  caption: "إعادة مُسرَّعة لبحث حقيقي — الوقت على البطاقة هو الوقت الفعلي.",
};

// ---------------------------------------------------------------------------
// The example — copied from item b9bf95a1 (header comment).
// ---------------------------------------------------------------------------

const QUESTION = "تم سحب سيارة موكلي من البنك وهو دافع 100 ألف أقساط، ما حقوقه؟";
const REPORT_TITLE = "سحب البنك سيارة الموكلي بعد دفع 100 ألف أقساط";

const REPORT_SECTIONS = [
  "متى يكون سحب السيارة نظامياً؟",
  "حقوقه المالية",
  "التعويض",
  "المسار الإجرائي",
  "إن كان النظام القديم هو المنطبق",
] as const;

const FUNNEL = [
  { value: "55", label: "مصدرًا وجدها البحث" },
  { value: "20", label: "مرجعًا بُني عليها التقرير" },
  { value: "02:02", label: "من السؤال إلى التقرير" },
] as const;

/** Where the 20 cited references came from. */
const CITED_BY_SOURCE = [
  { n: 18, label: "من الأنظمة واللوائح", tint: "text-sky-600 dark:text-sky-400", icon: Scale },
  { n: 2, label: "من دليل الخدمات الحكومية", tint: "text-emerald-600 dark:text-emerald-400", icon: Building2 },
] as const;

interface ExampleRef {
  n: number;
  kind: "regulation" | "service";
  title: string;
  part: string;
}

/** The references the excerpt cites, in the order it cites them. */
const EXCERPT_REFS: readonly ExampleRef[] = [
  { n: 17, kind: "regulation", title: "نظام التنفيذ", part: "الباب الثالث: السند التنفيذي" },
  {
    n: 22,
    kind: "regulation",
    title: "نظام ضمان الحقوق بالأموال المنقولة",
    part: "الفصل الثامن: التنفيذ على الضمانة",
  },
  {
    n: 19,
    kind: "regulation",
    title: "اللائحة التنفيذية لنظام ضمان الحقوق بالأموال المنقولة",
    part: "الفصل الأول: أحكام عامة",
  },
  {
    n: 41,
    kind: "regulation",
    title: "الصيغة النموذجية لعقد التمويل الاستهلاكي للأفراد",
    part: "جدول سداد الأقساط لعقود التمويل الاستهلاكي",
  },
  { n: 46, kind: "service", title: "الإقرار بسداد دين", part: "خدمة حكومية · وزارة العدل" },
] as const;

const REF_KIND = {
  regulation: { icon: Scale, tint: "text-sky-600 dark:text-sky-400" },
  service: { icon: Building2, tint: "text-emerald-600 dark:text-emerald-400" },
} as const;

// ---------------------------------------------------------------------------
// Small pieces
// ---------------------------------------------------------------------------

/**
 * The library citation `[n]` — same look as the report's marker. `after` is the
 * punctuation that follows it, kept on the same line as the chip.
 */
function Cite({ n, after }: { n: number; after?: string }) {
  const chip = (
    <span
      dir="ltr"
      style={{ unicodeBidi: "isolate" }}
      className="mx-0.5 inline-flex h-[1.25rem] min-w-[1.4rem] items-center justify-center rounded bg-primary/10 px-1 align-baseline text-xs font-semibold tabular-nums text-primary"
    >
      [{n}]
    </span>
  );
  if (!after) return chip;
  return (
    <span className="whitespace-nowrap">
      {chip}
      {after}
    </span>
  );
}

function SectionHeading({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="mx-auto max-w-2xl text-center">
      <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">{title}</h2>
      {children && (
        <div className="mt-3 text-base leading-relaxed text-muted-foreground">{children}</div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export function DeepSearchView() {
  return (
    <main>
      {/* Hero + the replay */}
      <section className="border-b border-border/60 bg-muted/20">
        <div className="mx-auto max-w-3xl px-4 py-16 text-center sm:py-20">
          <span className="inline-flex items-center rounded-full border border-primary/30 bg-primary/5 px-3 py-1 text-xs font-medium text-primary">
            تعرّف على ريحان
          </span>
          <h1 className="mt-5 text-3xl font-bold leading-tight tracking-tight text-foreground sm:text-4xl">
            البحث العميق في ريحان
          </h1>
          <p className="mx-auto mt-4 max-w-2xl text-lg font-semibold leading-relaxed text-foreground">
            يخطّط، يبحث، يفلتر، يكتب
          </p>
          <p className="mx-auto mt-3 max-w-2xl text-base leading-relaxed text-muted-foreground">
            تكتب سؤالك، فيمرّ ريحان على الأنظمة والأحكام والتعاميم والخدمات
            الحكومية والمبادئ القضائية، ويُبقي منها ما يخدم سؤالك، ثم يكتب لك
            تحليلاً قانونياً كل نقطة فيه بمرجعها.
          </p>
          <div className="mt-10">
            <SearchReplay script={DEEP_REPLAY} />
          </div>
        </div>
      </section>

      {/* The five sources */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:py-20">
        <SectionHeading title="يبحث في خمسة مصادر رسمية">
          <p>
            يحدّد ريحان أيّ هذه المصادر يخدم سؤالك ويبحث فيها، ثم لا يُبقي إلا ما
            يتصل بسؤالك.
          </p>
        </SectionHeading>
        <ul className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {SOURCES.map((source) => {
            const Icon = source.icon;
            return (
              <li
                key={source.name}
                className="flex flex-col rounded-2xl border border-border bg-card p-5 shadow-sm"
              >
                <div className="flex items-center gap-2">
                  <Icon aria-hidden="true" className={cn("h-5 w-5 shrink-0", source.tint)} />
                  <h3 className="text-sm font-bold text-foreground">{source.name}</h3>
                </div>
                <p className="mt-4 text-2xl font-bold tabular-nums text-foreground">
                  {source.count}
                </p>
                <p className="text-xs font-medium text-muted-foreground">{source.unit}</p>
                <p className="mt-3 flex-1 text-sm leading-7 text-muted-foreground">
                  {source.body}
                </p>
                {source.href && (
                  <Link
                    href={source.href}
                    className="mt-4 inline-flex items-center gap-1 text-xs font-semibold text-primary underline-offset-4 hover:underline"
                  >
                    تصفّحها في المكتبة
                    <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />
                  </Link>
                )}
              </li>
            );
          })}
        </ul>
      </section>

      {/* The result — the replay's real run */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-5xl px-4 py-16 sm:py-20">
          <SectionHeading title="النتيجة: تحليل قانوني بمراجعه">
            <p>البحث نفسه الذي رأيته في الأعلى، وما خرج منه.</p>
          </SectionHeading>

          <ol className="mx-auto mt-10 grid max-w-3xl grid-cols-3 gap-3">
            {FUNNEL.map((step) => (
              <li
                key={step.label}
                className="rounded-xl border border-border bg-card px-3 py-4 text-center"
              >
                <p className="text-2xl font-bold tabular-nums text-foreground sm:text-3xl">
                  {step.value}
                </p>
                <p className="mt-1 text-xs leading-5 text-muted-foreground sm:text-sm">
                  {step.label}
                </p>
              </li>
            ))}
          </ol>
          <p className="mt-4 flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <span>مراجع التقرير:</span>
            {CITED_BY_SOURCE.map((s) => {
              const Icon = s.icon;
              return (
                <span key={s.label} className="inline-flex items-center gap-1.5">
                  <Icon aria-hidden="true" className={cn("h-3.5 w-3.5", s.tint)} />
                  <span className="tabular-nums font-semibold text-foreground">{s.n}</span>
                  {s.label}
                </span>
              );
            })}
          </p>

          <div className="mt-10 grid gap-5 lg:grid-cols-5">
            {/* The report excerpt */}
            <article className="rounded-2xl border border-border bg-card p-5 shadow-sm sm:p-6 lg:col-span-3">
              <p className="text-xs font-semibold text-muted-foreground">السؤال</p>
              <p className="mt-1 text-sm font-semibold leading-7 text-foreground">{QUESTION}</p>

              <div className="mt-5 border-t border-border pt-5">
                <p className="text-xs font-semibold text-primary">تحليل قانوني</p>
                <h3 className="mt-1 text-lg font-bold leading-8 text-foreground">
                  {REPORT_TITLE}
                </h3>
                <div className="mt-3 space-y-4 text-sm leading-8 text-foreground/90">
                  <p>
                    حقوق موكلك تنحصر في ثلاثة أمور: أن يُحسب ما دفعه (100 ألف ريال)
                    من الأقساط ضمن المسدد، وأن تُخصم حصيلة بيع السيارة من المتبقي
                    فيُرد إليه ما زاد، وأن يُعوَّض إذا سُحبت السيارة أو بيعت بغير
                    الطريق النظامي.
                  </p>
                  <h4 className="text-base font-bold text-foreground">
                    1) متى يكون سحب السيارة نظامياً؟
                  </h4>
                  <p>
                    الأصل أن التنفيذ الجبري لا يجوز إلا بسند تنفيذي، ويتولاه قاضي
                    التنفيذ لا الدائن بنفسه <Cite n={17} after="." /> ويستثنى من ذلك حق البنك
                    في التنفيذ غير القضائي على الضمانة إذا اتُّفق عليه كتابةً قبل
                    حصول الإخلال، ويكون بيعاً بالمزاد العلني أو بيعاً مباشراً أو
                    تملكاً <Cite n={22} after="،" /> ومع ذلك يلزمه إنذار الضامن بوقوع الإخلال،
                    وأن يكون البيع بسعر عادل <Cite n={19} after="." />
                  </p>
                  <p aria-hidden="true" className="text-center text-muted-foreground">
                    …
                  </p>
                  <h4 className="text-base font-bold text-foreground">4) المسار الإجرائي</h4>
                  <p>
                    <span className="font-semibold text-foreground">إثبات السداد:</span>{" "}
                    جدول سداد الأقساط في العقد يبين المدفوع والمتبقي من مبلغ التمويل
                    وكلفة الأجل <Cite n={41} after="،" /> ويُستكمل بكشوف الحساب والإيصالات؛
                    ويمكن كذلك توثيق الإقرار بسداد الدين إلكترونياً عبر بوابة ناجز{" "}
                    <Cite n={46} after="." />
                  </p>
                </div>
              </div>

              <div className="mt-5 border-t border-border pt-4">
                <p className="text-xs font-semibold text-muted-foreground">
                  وفي التقرير كاملاً
                </p>
                <ol className="mt-2 flex flex-wrap gap-1.5">
                  {REPORT_SECTIONS.map((title, i) => (
                    <li
                      key={title}
                      className="rounded-full bg-muted px-2.5 text-xs leading-6 text-muted-foreground"
                    >
                      <span className="tabular-nums">{i + 1})</span> {title}
                    </li>
                  ))}
                </ol>
              </div>
            </article>

            {/* The references the excerpt cites */}
            <aside className="rounded-2xl border border-border bg-card p-5 shadow-sm sm:p-6 lg:col-span-2">
              <h3 className="text-sm font-bold text-foreground">مراجع هذا المقتطف</h3>
              <ul className="mt-4 space-y-3">
                {EXCERPT_REFS.map((ref) => {
                  const { icon: Icon, tint } = REF_KIND[ref.kind];
                  return (
                    <li key={ref.n} className="flex items-start gap-2.5">
                      <Cite n={ref.n} />
                      <div className="min-w-0 flex-1">
                        <p className="flex items-start gap-1.5 text-sm font-semibold leading-6 text-foreground">
                          <Icon
                            aria-hidden="true"
                            className={cn("mt-1 h-3.5 w-3.5 shrink-0", tint)}
                          />
                          {ref.title}
                        </p>
                        <p className="text-xs leading-5 text-muted-foreground">{ref.part}</p>
                      </div>
                    </li>
                  );
                })}
              </ul>
              <p className="mt-5 border-t border-border pt-4 text-xs leading-6 text-muted-foreground">
                في التطبيق، رقم المرجع يفتح لك نص المادة أو الخدمة من مصدرها
                الرسمي.
              </p>
            </aside>
          </div>

          <p className="mx-auto mt-6 max-w-2xl text-center text-sm leading-relaxed text-muted-foreground">
            في هذا السؤال جاءت المراجع من مصدرين: الأنظمة واللوائح، ودليل الخدمات
            الحكومية — فالبحث يُبقي من كل مصدر ما يتصل بسؤالك فقط.
          </p>
        </div>
      </section>

      {/* Time + cost */}
      <section className="border-t border-border">
        <div className="mx-auto max-w-3xl px-4 py-16 sm:py-20">
          <SectionHeading title="الوقت والكلفة" />
          <ul className="mt-8 grid gap-4 sm:grid-cols-2">
            <li className="flex items-start gap-4 rounded-xl border border-border bg-card p-4">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <Clock aria-hidden="true" className="h-5 w-5" />
              </div>
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                  <span className="text-sm font-bold text-foreground">الوقت</span>
                  <span className="text-sm font-bold text-primary">من 3 إلى 5 دقائق</span>
                </p>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                  وبحث المثال اكتمل في 02:02. ويمكنك تركه يعمل في الخلفية
                  والانشغال بشيء آخر — ستجد الإجابة بانتظارك.
                </p>
              </div>
            </li>
            <li className="flex items-start gap-4 rounded-xl border border-border bg-card p-4">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <Coins aria-hidden="true" className="h-5 w-5" />
              </div>
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                  <span className="text-sm font-bold text-foreground">الكلفة</span>
                  <span className="text-sm font-bold text-primary">5–10 نقاط</span>
                </p>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                  للبحث الواحد، من رصيد باقتك. وفي الباقة المجانية بحث عميق واحد
                  كل 30 يوماً لتجربته.
                </p>
              </div>
            </li>
          </ul>
          <p className="mt-6 text-center text-sm leading-relaxed text-muted-foreground">
            حدود الجلسة والأسبوع لكل باقة في «
            <Link
              href="/learn/usage-limits"
              className="font-semibold text-primary underline-offset-4 hover:underline"
            >
              سياسة حد الاستخدام
            </Link>
            ».
          </p>
        </div>
      </section>

      {/* CTA */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-3xl px-4 py-16 text-center sm:py-20">
          <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            ابدأ بسؤالك
          </h2>
          <p className="mx-auto mt-3 max-w-xl text-base leading-relaxed text-muted-foreground">
            اكتب سؤالك القانوني كما تكتبه لزميلك، ودع ريحان يبحث لك.
          </p>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            <Link href="/chat" className={cn(buttonVariants({ size: "lg" }), "text-sm font-semibold")}>
              جرّب البحث العميق
            </Link>
            <Link
              href="/pricing"
              className={cn(
                buttonVariants({ variant: "outline", size: "lg" }),
                "text-sm font-semibold",
              )}
            >
              الباقات والأسعار
            </Link>
          </div>
          <Link
            href="/learn/comprehensive-search"
            className="mx-auto mt-10 flex max-w-xl items-center gap-4 rounded-2xl border border-border bg-card p-4 text-start transition-colors hover:border-primary/40 hover:bg-muted/30"
          >
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <Layers aria-hidden="true" className="h-5 w-5" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-bold text-foreground">
                عندك مستندات قضية؟ البحث الشامل
              </span>
              <span className="block text-xs leading-6 text-muted-foreground">
                بحث عميق لكل خيط من خيوط قضيتك، في تقرير واحد متكامل.
              </span>
            </span>
            <ArrowLeft aria-hidden="true" className="h-4 w-4 shrink-0 text-primary" />
          </Link>
        </div>
      </section>
    </main>
  );
}
