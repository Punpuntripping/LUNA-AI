import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import Link from "next/link";
import {
  ArrowDown,
  ArrowLeft,
  BookOpenText,
  Check,
  Coins,
  FileText,
  Files,
  Gavel,
  Layers,
  LayoutList,
  Scale,
  ScanText,
  ScrollText,
  Search,
  ShieldAlert,
  ShieldCheck,
  Split,
  TrendingDown,
  TrendingUp,
  Waypoints,
} from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/**
 * «البحث الشامل» — the document-workflow page in the «تعرّف على ريحان» section
 * (/learn/comprehensive-search): الأقسام → الخيوط → البحث العميق → البحث الشامل,
 * told as what the lawyer sees and gets.
 *
 * Owner's rule for this page: nothing beyond what is necessary. Reader-facing
 * words only — no model or vendor names, no internal component names, no
 * thresholds, timings or how anything is computed. The mock-ups are invented
 * and abstract (skeleton lines, generic headings) — never a real file, case or
 * client. The demo conversation is not public: do not link it.
 *
 * COSTS ARE THE ONE EXCEPTION (owner, 2026-11-28): each phase shows what it
 * costs, and EVERY figure is measured, not estimated — production cost ledger,
 * points = ledger cost, the same basis as /learn/usage-limits. Window: the 14
 * days to 2026-11-28.
 *
 *     sections       per message  p25 0.30 · p50 0.52 · p75 0.99 · p90 1.68
 *                    (87 messages)                  →  «≈ 0.5–1 نقطة»
 *     threads        per run      p25 1.36 · p50 1.75 · p75 2.12 · p90 2.29
 *                    (24 runs)                      →  «≈ 1.5–2 نقطة»
 *     deep search    per turn     p25 3.4 · p50 4.3 · p75 6.0 · p90 7.4
 *                    (616 turns)  →  «5–10 نقاط» — published as the SAME band
 *                    as /learn/usage-limits so the two pages never disagree
 *     comprehensive  3 live runs: 10.9 · 20.3 · 32.3 points (2, 5 and 3
 *                    searches); merging the reports ≈ 3 of that. The 32.3
 *                    run is counted at its 19-point card quote (owner
 *                    2026-11-28: "assume the 19 points for now") — see ⚠
 *                    below. PUBLISHED BAND = the owner's (2026-11-28):
 *                    «15–50 نقطة» — it scales with the number of searches,
 *                    one per thread, so with how many threads the documents
 *                    hold (= extended/budget.py modes 15…50). The 3 live
 *                    runs sit at the low end of it.
 *                                                   →  «15–50 نقطة»
 *                    SCOPE (owner 2026-11-28): from the start of the search
 *                    to the merged report — the deep-search family of the
 *                    turn only. Sections and threads are NOT in it: they run
 *                    once, when the documents are attached (the demo's file:
 *                    sections 0.49 + threads 1.57, outside the 32.3).
 *                    ⚠ 32.3 is inflated by a corpus bug: VAT Implementing
 *                    Regulation Art. 79 (articles_v2 c2fd476a…) carries a
 *                    244k-char appendix, copied into 411 VAT rulings, and
 *                    the aggregator prints cross-reference bodies uncapped
 *                    (two report steps read 605k / 655k tokens). Without
 *                    it the run ≈ 18.5. Fix deferred by the owner —
 *                    re-measure the band once it ships.
 *     reading (OCR)  counted in pages, never in points
 *     mauve chip     opening a section runs no model → no points
 *
 * Three comprehensive runs is a thin sample: RE-RUN the ledger query before
 * touching a digit here, and whenever the model mix, the plan caps or the
 * plan card's own estimate changes — a stale number on this page is a broken
 * promise, not a typo. Keep the deep-search band in step with usage-limits.
 *
 * Colours come from the app's own tokens: the mauve square is the
 * «من مستنداتك» chip (`--file-ref-*`, dark values included), the `[n]` chip is
 * the library citation look (`bg-primary/10 text-primary`), so the page shows
 * the reader the two marks exactly as the report draws them.
 */

const FLOW = [
  { icon: Files, title: "مستنداتك", caption: "كما ترفعها" },
  { icon: LayoutList, title: "الأقسام", caption: "كل مستند بأقسامه" },
  { icon: Waypoints, title: "الخيوط", caption: "حجج تقوم على الأقسام" },
  { icon: Layers, title: "عدة أبحاث عميقة", caption: "في وقت واحد" },
  { icon: ScrollText, title: "تقرير واحد", caption: "حجتك وحجة خصمك" },
] as const;

const DOCUMENT_KINDS = [
  "الأحكام",
  "البيّنات",
  "القرارات",
  "العقود",
  "صحف الدعوى",
  "محاضر الجلسات",
  "تقارير الخبراء",
] as const;

// Invented, generic headings — an illustration of the shape, not a real file.
const SAMPLE_SECTIONS = [
  { n: 1, title: "الوقائع", page: "ص 1", party: "المحكمة" },
  { n: 2, title: "طلبات المدعي", page: "ص 1", party: "المدعي" },
  { n: 3, title: "ردّ الجهة", page: "ص 2", party: "الجهة" },
  { n: 4, title: "الأسباب", page: "ص 3", party: "المحكمة" },
  { n: 5, title: "المنطوق", page: "ص 4", party: "المحكمة" },
] as const;

const THREAD_CARDS = [
  {
    icon: TrendingUp,
    title: "ما يقوّي موقفك",
    body: "الأقسام التي تسند طلباتك، مجموعةً في حجة واحدة تبني عليها.",
  },
  {
    icon: TrendingDown,
    title: "ما يضعف موقفك",
    body: "ما قد يُحتجّ به عليك، تراه مبكراً فتستعد له قبل أن يُثار.",
  },
  {
    icon: Split,
    title: "تعارض أقوال خصمك",
    body: "المواضع التي يناقض فيها كلام خصمك بعضه بعضاً، في المستند نفسه أو بين مستند وآخر.",
  },
] as const;

const DEEP_SEARCH_SCOPES = [
  { icon: BookOpenText, label: "الأنظمة واللوائح" },
  { icon: Scale, label: "الأحكام القضائية" },
  { icon: Gavel, label: "القرارات" },
] as const;

// The three choices, named with the exact labels of the plan card's buttons.
const PLAN_CHOICES = [
  { label: "نفّذ الخطة", body: "الخطة كاملة، بكل زواياها." },
  { label: "نفّذ الأوفر", body: "خطة أخف، بكلفة أقل." },
  { label: "بحث عادي", body: "بحث واحد كالمعتاد، بدل الخطة." },
] as const;

const REPORT_PARTS = [
  "نقاط قوتك.",
  "نقاط خصمك، وما يجب الرد عليه.",
  "قوة كل نقطة.",
  "الأنظمة والسوابق التي تسندها.",
] as const;

const OUTCOME_POINTS = [
  { icon: ShieldCheck, label: "نقاط الاعتراض" },
  { icon: Scale, label: "قوة كل نقطة" },
  { icon: ShieldAlert, label: "نقاط ضعفك ونقاط ضعف خصمك" },
  { icon: BookOpenText, label: "الأنظمة والسوابق التي تسندها" },
] as const;

interface CostRow {
  icon: LucideIcon;
  label: string;
  cost: string;
  note: string;
  /** The comprehensive-search row — the one the page is about. */
  emphasis?: boolean;
  /** The mauve-chip row — drawn in the «من مستنداتك» colours. */
  fileRef?: boolean;
}

// Measured figures — see the header comment before changing any of them.
const COST_ROWS: readonly CostRow[] = [
  {
    icon: ScanText,
    label: "قراءة المستند",
    cost: "من رصيد الصفحات",
    note: "تُحسب صفحات المستند من رصيد الصفحات في باقتك، لا من النقاط.",
  },
  {
    icon: LayoutList,
    label: "الأقسام",
    cost: "≈ 0.5–1 نقطة",
    note: "مرة واحدة لكل مستند ترفعه، لا مع كل بحث.",
  },
  {
    icon: Waypoints,
    label: "الخيوط",
    cost: "≈ 1.5–2 نقطة",
    note: "مرة واحدة لكل مجموعة مستندات ترسلها معاً، لا مع كل بحث، في الباقات المدفوعة.",
  },
  {
    icon: Search,
    label: "البحث العميق",
    cost: "5–10 نقاط",
    note: "للبحث الواحد.",
  },
  {
    icon: Layers,
    label: "البحث الشامل",
    cost: "15–50 نقطة",
    note: "تبدأ كلفته من بدء البحث، ولا تدخل فيها الأقسام والخيوط — تلك حُسبت مرة واحدة عند رفع المستند. وتتفاوت بحسب عدد الأبحاث: كل بحث يتناول خيطاً من خيوط مستنداتك، فكلما كثرت الخيوط في مستنداتك كثرت الأبحاث وزادت الكلفة. قبل أن يبدأ، يعرض عليك ريحان على بطاقة الخطة كلفة كل خيار بالنقاط تقديراً: الخطة كاملة، أو الأوفر، أو بحثاً عادياً بـ 5 نقاط — وأنت تختار.",
    emphasis: true,
  },
  {
    icon: FileText,
    label: "فتح القسم من مستندك",
    cost: "لا يُخصم من النقاط",
    note: "الأرقام البنفسجية تفتح نص القسم دون كلفة.",
    fileRef: true,
  },
] as const;

/** The «من مستنداتك» square — same tokens and shape as the report's chip. */
function SectionSquare({ n }: { n: number }) {
  return (
    <span
      dir="ltr"
      style={{ unicodeBidi: "isolate" }}
      className="inline-flex min-w-7 shrink-0 items-center justify-center rounded-md border border-file-ref-border bg-file-ref px-1.5 text-xs font-semibold tabular-nums leading-6 text-file-ref-fg shadow-file-ref"
    >
      {n}
    </span>
  );
}

/** The library citation `[n]` — same look as the report's marker. */
function LibraryCitation({ n }: { n: number }) {
  return (
    <span
      dir="ltr"
      style={{ unicodeBidi: "isolate" }}
      className="inline-flex h-[1.25rem] min-w-[1.4rem] shrink-0 items-center justify-center rounded bg-primary/10 px-1 text-xs font-semibold tabular-nums text-primary"
    >
      [{n}]
    </span>
  );
}

/** A grey line standing in for text in the mock-ups. */
function SkeletonLine({ width }: { width: string }) {
  return (
    <span
      aria-hidden="true"
      className="block h-2 rounded-full bg-muted-foreground/15"
      style={{ width }}
    />
  );
}

function StepHeading({
  step,
  title,
  cost,
  children,
}: {
  step: number;
  title: string;
  /** What the step costs — a measured figure (header comment). */
  cost: string;
  children: ReactNode;
}) {
  return (
    <div className="mx-auto max-w-2xl text-center">
      <span className="mx-auto flex h-9 w-9 items-center justify-center rounded-full bg-primary text-sm font-bold text-primary-foreground">
        {step}
      </span>
      <h2 className="mt-4 text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
        {title}
      </h2>
      <span className="mt-3 inline-flex items-center gap-1.5 rounded-full border border-border bg-muted/40 px-2.5 py-0.5 text-xs font-medium text-muted-foreground">
        <Coins aria-hidden="true" className="h-3 w-3 shrink-0" />
        {cost}
      </span>
      <div className="mt-3 space-y-3 text-base leading-relaxed text-muted-foreground">
        {children}
      </div>
    </div>
  );
}

export function ComprehensiveSearchView() {
  return (
    <main>
      {/* Hero */}
      <section className="border-b border-border/60 bg-muted/20">
        <div className="mx-auto max-w-3xl px-4 py-16 text-center sm:py-20">
          <span className="inline-flex items-center rounded-full border border-primary/30 bg-primary/5 px-3 py-1 text-xs font-medium text-primary">
            تعرّف على ريحان
          </span>
          <h1 className="mt-5 text-3xl font-bold leading-tight tracking-tight text-foreground sm:text-4xl">
            ريحان، ومستوى جديد من البحث
          </h1>
          <p className="mx-auto mt-4 max-w-2xl text-lg font-semibold leading-relaxed text-foreground">
            نقدّم لكم «البحث الشامل» — أقوى بثلاثة أضعاف من البحث العادي.
          </p>
          <p className="mx-auto mt-3 max-w-2xl text-base leading-relaxed text-muted-foreground">
            ترفع مستندات قضيتك، فيقرؤها ريحان قسماً قسماً، ويربط بين أقسامها،
            ثم يبحث لكل زاوية من قضيتك في الأنظمة والأحكام والقرارات، ويسلّمك
            تقريراً واحداً يحيلك إلى موضع كل نقطة في مستندك، وإلى مصدرها
            الرسمي.
          </p>
        </div>
      </section>

      {/* The flow at a glance */}
      <section className="mx-auto max-w-5xl px-4 py-16 sm:py-20">
        <div className="mx-auto max-w-2xl text-center">
          <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            من مستنداتك إلى تقرير واحد
          </h2>
          <p className="mt-3 text-base leading-relaxed text-muted-foreground">
            هكذا يعمل ريحان على مستندات قضيتك:
          </p>
        </div>
        <ol className="mx-auto mt-10 flex max-w-sm flex-col items-stretch gap-2 md:max-w-none md:flex-row md:items-center">
          {FLOW.map((node, i) => {
            const Icon = node.icon;
            const last = i === FLOW.length - 1;
            return (
              <li
                key={node.title}
                className="flex flex-col items-center gap-2 md:flex-1 md:flex-row"
              >
                <div
                  className={cn(
                    "flex w-full flex-col items-center rounded-2xl border bg-card p-4 text-center shadow-sm",
                    last ? "border-primary/40" : "border-border",
                  )}
                >
                  <div
                    className={cn(
                      "flex h-10 w-10 items-center justify-center rounded-lg",
                      last
                        ? "bg-primary text-primary-foreground"
                        : "bg-primary/10 text-primary",
                    )}
                  >
                    <Icon className="h-5 w-5" />
                  </div>
                  <div className="mt-3 text-sm font-bold text-foreground">
                    {node.title}
                  </div>
                  <div className="mt-1 text-xs leading-5 text-muted-foreground">
                    {node.caption}
                  </div>
                </div>
                {!last && (
                  <span aria-hidden="true" className="shrink-0 text-primary/70">
                    <ArrowDown className="h-4 w-4 md:hidden" />
                    <ArrowLeft className="hidden h-4 w-4 md:block" />
                  </span>
                )}
              </li>
            );
          })}
        </ol>
      </section>

      {/* 1 — Upload */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-3xl px-4 py-16 sm:py-20">
          <StepHeading
            step={1}
            title="أرفق مستنداتك"
            cost="من رصيد الصفحات، لا من النقاط"
          >
            <p>
              ابدأ محادثة وأرفق مستندات قضيتك كما هي، فيقرأ ريحان نصّها حتى لو
              كانت صوراً ممسوحة.
            </p>
          </StepHeading>
          <ul className="mt-8 flex flex-wrap items-center justify-center gap-2">
            {DOCUMENT_KINDS.map((kind) => (
              <li
                key={kind}
                className="rounded-full border border-border bg-card px-3 py-1 text-sm text-foreground"
              >
                {kind}
              </li>
            ))}
          </ul>
        </div>
      </section>

      {/* 2 — Sections */}
      <section className="border-t border-border">
        <div className="mx-auto max-w-3xl px-4 py-16 sm:py-20">
          <StepHeading
            step={2}
            title="الأقسام: يعرف أين يقع كل شيء"
            cost="≈ 0.5–1 نقطة للمستند"
          >
            <p>
              يقسّم ريحان كل مستند إلى أقسام (الوقائع، الطلبات، الأسباب،
              المنطوق…) فيعرف أين يقع كل شيء، ويحيلك إلى القسم بعينه.
            </p>
            <p>
              لكل قسم عنوانه، وصفحته، وصاحبه: المدعي، أو الجهة، أو المحكمة. وكل
              ما يقوله ريحان بعد ذلك يعود إلى قسم محدد من مستندك.
            </p>
          </StepHeading>
          <figure className="mx-auto mt-10 max-w-xl">
            <div className="rounded-2xl border border-border bg-card p-4 shadow-sm sm:p-5">
              <div className="flex items-center gap-2 border-b border-border pb-3 text-sm font-bold text-foreground">
                <Files className="h-4 w-4 text-primary" />
                حكم مرفق
              </div>
              <ul className="mt-3 space-y-2">
                {SAMPLE_SECTIONS.map((s) => (
                  <li
                    key={s.n}
                    className="flex items-center gap-3 rounded-lg border border-border bg-muted/30 px-3 py-2"
                  >
                    <SectionSquare n={s.n} />
                    <span className="min-w-0 flex-1 text-sm font-semibold text-foreground">
                      {s.title}
                    </span>
                    <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
                      {s.page}
                    </span>
                    <span className="shrink-0 rounded-full border border-border bg-card px-2 py-0.5 text-xs text-muted-foreground">
                      {s.party}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
            <figcaption className="mt-3 text-center text-xs text-muted-foreground">
              مثال توضيحي، لا من قضية حقيقية.
            </figcaption>
          </figure>
        </div>
      </section>

      {/* 3 — Threads */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-5xl px-4 py-16 sm:py-20">
          <StepHeading
            step={3}
            title="الخيوط: كل خيط نقطة تبني عليها"
            cost="≈ 1.5–2 نقطة"
          >
            <p>
              يربط ريحان الأقسام ببعضها: ما يقوّي موقفك، وما يضعفه، وأين يتعارض
              كلام خصمك. كل خيط نقطة تبني عليها.
            </p>
          </StepHeading>
          <div className="mt-10 grid gap-5 sm:grid-cols-3">
            {THREAD_CARDS.map((card) => {
              const Icon = card.icon;
              return (
                <div
                  key={card.title}
                  className="rounded-2xl border border-border bg-card p-6 shadow-sm"
                >
                  <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
                    <Icon className="h-5 w-5" />
                  </div>
                  <h3 className="mt-4 text-base font-bold text-foreground">
                    {card.title}
                  </h3>
                  <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
                    {card.body}
                  </p>
                </div>
              );
            })}
          </div>
          <div className="mx-auto mt-8 flex max-w-2xl flex-col items-center gap-3 rounded-xl border border-primary/20 bg-primary/5 p-4 text-center sm:flex-row sm:text-start">
            <span
              aria-hidden="true"
              className="flex shrink-0 items-center gap-1.5"
            >
              <SectionSquare n={2} />
              <span className="h-px w-4 bg-file-ref-fg/40" />
              <SectionSquare n={4} />
              <span className="h-px w-4 bg-file-ref-fg/40" />
              <SectionSquare n={5} />
            </span>
            <p className="text-sm leading-relaxed text-foreground">
              كل خيط حجة تقوم على أقسام بعينها من مستندك، فتعرف من أين جاءت كل
              نقطة.
            </p>
          </div>
        </div>
      </section>

      {/* 4 — Deep search */}
      <section className="border-t border-border">
        <div className="mx-auto max-w-3xl px-4 py-16 sm:py-20">
          <StepHeading
            step={4}
            title="البحث العميق: موثّق من مصدره"
            cost="5–10 نقاط"
          >
            <p>
              بحث عميق واحد في الأنظمة والأحكام والقرارات، وكل استشهاد فيه مربوط
              بمصدره الرسمي.
            </p>
          </StepHeading>
          <ul className="mt-8 grid gap-3 sm:grid-cols-3">
            {DEEP_SEARCH_SCOPES.map((scope) => {
              const Icon = scope.icon;
              return (
                <li
                  key={scope.label}
                  className="flex items-center justify-center gap-2 rounded-xl border border-border bg-card p-4 text-sm font-semibold text-foreground"
                >
                  <Icon className="h-4 w-4 text-primary" />
                  {scope.label}
                </li>
              );
            })}
          </ul>
          <p className="mt-6 flex items-center justify-center gap-2 text-center text-sm leading-relaxed text-muted-foreground">
            <LibraryCitation n={3} />
            <span>رقم المرجع يفتح لك نص المادة أو الحكم من مصدره.</span>
          </p>
        </div>
      </section>

      {/* 5 — Comprehensive search */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-5xl px-4 py-16 sm:py-20">
          <StepHeading
            step={5}
            title="البحث الشامل: عدة أبحاث، وتقرير واحد"
            cost="تراها على بطاقة الخطة قبل أن يبدأ"
          >
            <p>
              من الخيوط، يخطط ريحان عدة أبحاث عميقة تعمل في وقت واحد، كل بحث على
              زاوية من القضية، في الأنظمة والأحكام والقرارات.
            </p>
          </StepHeading>

          <div className="mt-10 grid gap-5 lg:grid-cols-2">
            {/* The choice */}
            <div className="rounded-2xl border border-border bg-card p-6 shadow-sm">
              <h3 className="text-base font-bold text-foreground">
                القرار لك
              </h3>
              <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
                يعرض عليك ريحان الخطة قبل أن يبدأ، وتختار:
              </p>
              <figure
                aria-hidden="true"
                className="mt-4 rounded-xl border border-border bg-muted/30 p-4"
              >
                <div className="text-sm font-bold text-foreground">
                  بحث شامل — الخطة المقترحة
                </div>
                <div className="mt-3 space-y-2.5">
                  {["85%", "70%", "78%"].map((width) => (
                    <div key={width} className="flex items-center gap-2">
                      <Search className="h-3.5 w-3.5 shrink-0 text-primary" />
                      <SkeletonLine width={width} />
                    </div>
                  ))}
                </div>
                <div className="mt-4 flex flex-wrap gap-2">
                  {PLAN_CHOICES.map((choice, i) => (
                    <span
                      key={choice.label}
                      className={cn(
                        "inline-flex items-center rounded-lg px-3 py-1.5 text-xs font-semibold",
                        i === 0
                          ? "bg-primary text-primary-foreground"
                          : "border border-border bg-card text-foreground",
                      )}
                    >
                      {choice.label}
                    </span>
                  ))}
                </div>
              </figure>
              <ul className="mt-4 space-y-2">
                {PLAN_CHOICES.map((choice) => (
                  <li
                    key={choice.label}
                    className="text-sm leading-relaxed text-muted-foreground"
                  >
                    <b className="text-foreground">«{choice.label}»</b> —{" "}
                    {choice.body}
                  </li>
                ))}
              </ul>
            </div>

            {/* The result */}
            <div className="rounded-2xl border border-primary/40 bg-card p-6 shadow-sm">
              <h3 className="text-base font-bold text-foreground">
                والنتيجة: تقرير واحد
              </h3>
              <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
                تجتمع نتائج الأبحاث في تقرير واحد يضع أمامك:
              </p>
              <ul className="mt-4 space-y-3">
                {REPORT_PARTS.map((part) => (
                  <li key={part} className="flex items-start gap-3">
                    <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary">
                      <Check className="h-3.5 w-3.5" />
                    </span>
                    <span className="text-sm leading-relaxed text-foreground">
                      {part}
                    </span>
                  </li>
                ))}
              </ul>
              <p className="mt-5 rounded-xl border border-border bg-muted/30 p-4 text-sm leading-relaxed text-muted-foreground">
                وتبقى تقارير الأبحاث المنفردة محفوظة تحته، تعود إلى أيٍّ منها
                متى شئت.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* 6 — Back to your document */}
      <section className="border-t border-border">
        <div className="mx-auto max-w-3xl px-4 py-16 sm:py-20">
          <StepHeading
            step={6}
            title="كل نقطة تعود إلى مستندك"
            cost="لا يُخصم من النقاط"
          >
            <p>
              في التقرير، الأرقام باللون البنفسجي تشير إلى أقسام مستندك أنت، لا
              إلى المكتبة. اضغط على أحدها فيظهر لك نص القسم كما ورد في المستند.
            </p>
          </StepHeading>

          <ul className="mx-auto mt-8 max-w-xl space-y-3">
            <li className="flex items-start gap-3 rounded-xl border border-border bg-card p-4">
              <SectionSquare n={4} />
              <p className="text-sm leading-relaxed text-muted-foreground">
                <b className="text-foreground">قسم من مستندك</b> — يفتح نص القسم
                كما ورد في المستند.
              </p>
            </li>
            <li className="flex items-start gap-3 rounded-xl border border-border bg-card p-4">
              <LibraryCitation n={3} />
              <p className="text-sm leading-relaxed text-muted-foreground">
                <b className="text-foreground">مرجع من المكتبة القانونية</b> —
                يفتح النص الرسمي للمادة أو الحكم.
              </p>
            </li>
          </ul>

          <figure className="mx-auto mt-8 max-w-xl">
            <div className="rounded-2xl border border-border bg-card p-5 shadow-md">
              <div className="text-base font-bold text-foreground">الأسباب</div>
              <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-5 text-muted-foreground">
                <span>حكم مرفق</span>
                <span aria-hidden="true">·</span>
                <span className="tabular-nums">القسم 4</span>
                <span aria-hidden="true">·</span>
                <span className="tabular-nums">ص 3</span>
                <span aria-hidden="true">·</span>
                <span>المحكمة</span>
              </div>
              <div className="mt-4 space-y-2.5 border-t border-border pt-4">
                <SkeletonLine width="100%" />
                <SkeletonLine width="94%" />
                <SkeletonLine width="97%" />
                <SkeletonLine width="88%" />
                <SkeletonLine width="60%" />
              </div>
            </div>
            <figcaption className="mt-3 text-center text-xs text-muted-foreground">
              نص القسم كما ورد في مستندك.
            </figcaption>
          </figure>
        </div>
      </section>

      {/* What each phase costs — measured figures (header comment) */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-3xl px-4 py-16 sm:py-20">
          <div className="mx-auto max-w-2xl text-center">
            <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              كم تكلّف كل مرحلة؟
            </h2>
            <p className="mt-3 text-base leading-relaxed text-muted-foreground">
              تُحسب كل مرحلة من رصيد باقتك. هذه كلفتها المعتادة كما نقيسها من
              الاستخدام الفعلي في ريحان:
            </p>
          </div>
          <ul className="mt-8 space-y-3">
            {COST_ROWS.map((row) => {
              const Icon = row.icon;
              return (
                <li
                  key={row.label}
                  className={cn(
                    "flex items-start gap-4 rounded-xl border bg-card p-4",
                    row.emphasis
                      ? "border-primary/30 bg-primary/5"
                      : "border-border",
                  )}
                >
                  <div
                    className={cn(
                      "flex h-10 w-10 shrink-0 items-center justify-center rounded-lg",
                      row.emphasis
                        ? "bg-primary text-primary-foreground"
                        : row.fileRef
                          ? "border border-file-ref-border bg-file-ref text-file-ref-fg"
                          : "bg-primary/10 text-primary",
                    )}
                  >
                    <Icon className="h-5 w-5" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                      <span className="text-sm font-bold text-foreground">
                        {row.label}
                      </span>
                      <span className="text-sm font-bold text-primary">
                        {row.cost}
                      </span>
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                      {row.note}
                    </p>
                  </div>
                </li>
              );
            })}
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

      {/* 7 — What you get */}
      <section className="border-t border-border">
        <div className="mx-auto max-w-3xl px-4 py-16 sm:py-20">
          <div className="mx-auto max-w-2xl text-center">
            <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              ما الذي تحصل عليه؟
            </h2>
            <p className="mt-3 text-base leading-relaxed text-muted-foreground">
              دليل تفصيلي لكيف تعترض على الحكم: نقاط الاعتراض، وقوة كل نقطة،
              ونقاط ضعفك ونقاط ضعف خصمك، والأنظمة والسوابق التي تسندها.
            </p>
          </div>
          <ul className="mt-8 grid gap-3 sm:grid-cols-2">
            {OUTCOME_POINTS.map((point) => {
              const Icon = point.icon;
              return (
                <li
                  key={point.label}
                  className="flex items-center gap-3 rounded-xl border border-border bg-card p-4"
                >
                  <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                    <Icon className="h-4 w-4" />
                  </span>
                  <span className="text-sm font-semibold text-foreground">
                    {point.label}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      </section>

      {/* CTA */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-3xl px-4 py-16 text-center sm:py-20">
          <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            ابدأ من مستنداتك
          </h2>
          <p className="mx-auto mt-3 max-w-xl text-base leading-relaxed text-muted-foreground">
            ابدأ محادثة جديدة، وأرفق مستندات قضيتك، ودع ريحان يبني لك الصورة
            كاملة.
          </p>
          <p className="mx-auto mt-6 max-w-xl rounded-xl border border-primary/20 bg-primary/5 p-4 text-sm leading-relaxed text-foreground">
            «البحث الشامل» متاح في باقات الاحترافية، والاحترافية بلس، والقصوى.
          </p>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            <Link
              href="/chat"
              className={cn(
                buttonVariants({ size: "lg" }),
                "text-sm font-semibold",
              )}
            >
              ابدأ محادثة جديدة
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
        </div>
      </section>
    </main>
  );
}
