import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import Link from "next/link";
import {
  ArrowDown,
  ArrowLeft,
  BookOpenText,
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
  Waypoints,
} from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { SearchReplay, type ReplayScript } from "@/components/learn/SearchReplay";
import { ANGLE_KIND_STYLE } from "@/components/files/angles/angle-style";
import {
  ANGLE_KIND_HINTS,
  ANGLE_KIND_LABELS,
  ANGLE_STRENGTH_LABELS,
  EXTENDED_ANGLE_STATE_LABELS,
  type AngleKind,
  type ExtendedAngleState,
} from "@/lib/contracts";
import { cn } from "@/lib/utils";

/**
 * «البحث الشامل» — the document-workflow page in the «تعرّف على ريحان» section
 * (/learn/comprehensive-search), told in three steps: الخيوط → البحث العميق →
 * البحث الشامل (owner 2026-12-06: no sections step, no planner).
 *
 * THE EXAMPLE (owner 2026-12-06: "use the example from the test convo, the
 * examples from the WI"): every thread, report title, reference count, quote
 * and verdict below is copied — trimmed, digits made Latin — from the public
 * «البحث الشامل» demo conversation eec19452 on the test account:
 *   file      a3ca999c  GSTC VAT decision VD-2020-91 (published, anonymised)
 *   threads   the merged item's metadata.angles (A1–A7), numbered here 1–7 in
 *             the order the three searches took them
 *   searches  06e502a6 (A1, A7 · 16 refs) · 57afacb3 (A2, A6, A3 · 35 refs)
 *             · 64929c4d (A5, A4 · 32 refs)
 *   merged    c5575468 (77 refs) — «الخلاصة» + metadata.angle_status notes
 * If the demo is ever re-run, re-copy from the new items; do not invent.
 * Never a customer's file or case here.
 *
 * Reader-facing words only — no model or vendor names, no internal component
 * names, no thresholds. The only timings are the hero replay's (owner
 * 2026-12-07: "add it to the extended search" — the /learn/deep-search
 * replay), and those are the demo run's own (see `SHAMIL_REPLAY`).
 *
 * COSTS (owner, 2026-11-28): each step shows what it costs, and EVERY figure
 * is measured, not estimated — production cost ledger, points = ledger cost,
 * the same basis as /learn/usage-limits. Window: the 14 days to 2026-11-28.
 *
 *     preparing a document (sections)  per message  p50 0.52  →  «≈ 0.5–1 نقطة»
 *     threads        per run      p25 1.36 · p50 1.75 · p75 2.12 →  «≈ 1.5–2 نقطة»
 *     deep search    per turn     p50 4.3 (616 turns) → «5–10 نقاط», the SAME
 *                    band as /learn/usage-limits so the two pages never disagree
 *     comprehensive  3 live runs 10.9 · 20.3 · 32.3 (2, 5 and 3 searches);
 *                    PUBLISHED BAND = the owner's «15–50 نقطة» — it scales with
 *                    the number of searches. Scope: from the start of the
 *                    search to the merged report; preparing the document and
 *                    the threads are NOT in it (they run once, on upload).
 *                    ⚠ 32.3 is inflated by the VAT Art. 79 corpus bug
 *                    (project memory vat-art79-aggregator-bloat); re-measure
 *                    once it ships.
 *     reading (OCR)  counted in pages, never in points
 *     mauve chip     opening a passage of your document runs no model → free
 *
 * RE-RUN the ledger query before touching a digit, and keep the deep-search
 * band in step with usage-limits.
 *
 * Colours come from the app's own tokens: thread kinds and verdict pills use
 * «الخيوط»'s mauve/sky (`ANGLE_KIND_STYLE`, the merged report's state pills),
 * the mauve square is the «من مستنداتك» chip (`--file-ref-*`), the `[n]` chip
 * is the library citation look — the page shows the marks as the app draws them.
 */

const FLOW = [
  { icon: Files, title: "مستنداتك", caption: "كما ترفعها" },
  { icon: Waypoints, title: "الخيوط", caption: "حجج قضيتك، لك وعليك" },
  { icon: Layers, title: "الأبحاث العميقة", caption: "بحث لكل خيط" },
  { icon: ScrollText, title: "البحث الشامل", caption: "تقرير واحد متكامل" },
] as const;

const DEEP_SEARCH_SCOPES = [
  { icon: BookOpenText, label: "الأنظمة واللوائح" },
  { icon: Scale, label: "الأحكام القضائية" },
  { icon: Gavel, label: "القرارات" },
] as const;

// ---------------------------------------------------------------------------
// The example — copied from the demo's items (header comment).
// ---------------------------------------------------------------------------

interface ExampleThread {
  n: number;
  kind: AngleKind;
  strength: "strong" | "medium";
  title: string;
  state: ExtendedAngleState;
  /** The merged report's verdict on the thread, trimmed. */
  verdict: string;
}

const THREADS: readonly ExampleThread[] = [
  {
    n: 1,
    kind: "strengthen",
    strength: "medium",
    title: "سبيل الطعن في القرار رغم النص على نهائيته",
    state: "open",
    verdict:
      "وصف القرار بأنه «نهائي واجب النفاذ» لا يغلق الاستئناف خلال ثلاثين يوماً من اليوم التالي للتسلّم، لكن الميعاد يبدو منقضياً منذ 2020، ويحسمه تاريخ التسلّم الفعلي.",
  },
  {
    n: 2,
    kind: "answer",
    strength: "medium",
    title: "الدفع بعدم التظلم الإداري ابتداءً أمام جهة الطعن",
    state: "answered",
    verdict:
      "يُواجَه الدفع بأن نصوص اللجان الخاصة تُقدَّم على القاعدة العامة للتظلم الإداري، وبأن قبول الدعوى شكلاً استقر بعدم اعتراض الهيئة عليه.",
  },
  {
    n: 3,
    kind: "attack",
    strength: "strong",
    title: "استنباط التوريدات (460,000) من إشعار سداد بلا إثبات مبلغ البيع",
    state: "open",
    verdict:
      "الأساس قوي في أن حد التسجيل يقوم على توريدات فعلية، لكن الإشعار صادر عن سداد المكلّف نفسه ولم ينكره، ويتوقف الحسم على قيمة البيع المثبتة في الصك.",
  },
  {
    n: 4,
    kind: "strengthen",
    strength: "medium",
    title: "تكييف بيع الفرد أرضه مرة واحدة كنشاط اقتصادي",
    state: "against",
    verdict:
      "اللائحة وقت القرار تعدّ التوريد العقاري نشاطاً اقتصادياً لأغراض التسجيل، والأحكام المتاحة رفضت هذا الدفع، فيبقى وجهاً مساعداً لا مستقلاً.",
  },
  {
    n: 5,
    kind: "attack",
    strength: "strong",
    title: "ميعاد التسجيل: تاريخان متعارضان وسابقة الميعاد لتاريخ البيع",
    state: "supported",
    verdict:
      "قيام المخالفة على ميعادين متعارضين سابقين لتاريخ البيع يخالف قاعدة الثلاثين يوماً من نهاية شهر تجاوز الحد، وأثره إبطال القرار لقصور التسبيب.",
  },
  {
    n: 6,
    kind: "attack",
    strength: "strong",
    title: "أساس غرامتي الإقرار والسداد وغياب تفصيل مبلغ 6,900 ريال",
    state: "supported",
    verdict:
      "القرار لم يبيّن النسبة المطبقة داخل نطاق 5%–25% ولا عدد أشهر السداد ولا عناصر 6,900 ريال، وهو قصور في التسبيب تقرره المحكمة الإدارية العليا.",
  },
  {
    n: 7,
    kind: "answer",
    strength: "medium",
    title: "الاحتجاج بالجهل أمام قاعدة «الجهل بالنظام لا يعذر به»",
    state: "answered",
    verdict:
      "القاعدة راسخة في اللجان، والرد العملي تحويل الطلب من الإلغاء إلى الحد الأدنى داخل النطاق وإعادة احتساب الأشهر.",
  },
] as const;

/** Thread 3, opened — as the threads pane shows it. */
const FEATURED_THREAD = {
  n: 3,
  argument:
    "بنى القرار بلوغ حد التسجيل على إشعار سداد ضريبة 23,000 ريال، فاستنبط منه مبيعات بـ 460,000 ريال، مع أنه أثبت أن المدعي أقرّ بالبيع «دون ذكر مبلغ الأرض التي تم بيعها». فإذا لم يكفِ الإشعار وحده لإثبات قيمة البيع، سقط أساس غرامة التسجيل وتبعتها الغرامتان المبنيتان عليها.",
  weakness:
    "إشعار السداد يثبت ضريبة 23,000 ريال، وهي 5% من 460,000، ولم ينكره المدعي أمام اللجنة.",
  question:
    "ما مدى كفاية الاستدلال بإشعار سداد ضريبة، دون مستند يبيّن قيمة التوريد ذاته، لإثبات بلوغ التوريدات حد التسجيل الإلزامي؟",
  places: [19, 13, 10, 18, 15],
} as const;

// ---------------------------------------------------------------------------
// The hero replay — the demo's «بحث شامل» run (run e83dda9c), timed from the
// «نفّذ الخطة» message (2026-11-28 13:59:09 UTC). No screen recording exists,
// so ONLY milestones the database proves are timed:
//   reports posted (workspace_items.created_at): search 3 (64929c4d) 01:55 ·
//     search 1 (06e502a6) 02:18 · search 2 (57afacb3) 02:40 → «اكتمل n من 3»
//   merger: right after the last report → merged item c5575468 at 06:49
//     (ledger: merger ran 246 s)
//   writing the chat answer: 06:49 → end of turn ≈ 07:11 (ledger flush 431.9 s)
// The plan was made BEFORE the clock (the plan card the user approved), so
// «يخطّط» is done from 00:00. Header details are the app card's own rotating
// labels (DeepSearchProgress EXTENDED_PHRASES) — cosmetic there too, not
// logged stage times; «تلخيص الإجابة للمحادثة» is the backend's writing label.
// ---------------------------------------------------------------------------

const SHAMIL_REPLAY: ReplayScript = {
  title: "بحث شامل",
  question:
    "هذا قرار صدر ضد موكلي. أريد دليلاً تفصيلياً لكيف أعترض عليه: ما نقاط الاعتراض، وما قوة كل نقطة، وما نقاط ضعفنا ونقاط ضعف الخصم؟",
  attachment: "قرار ضريبي VD-2020-91.pdf",
  marks: [
    [0, 0],
    [115, 3600],
    [138, 4400],
    [160, 5200],
    [409, 10400],
    [431, 11800],
  ],
  details: [
    [0, "تجهيز البحوث المتوازية…"],
    [8, "البحث في المصادر…"],
    [45, "مطابقة النتائج بالأسئلة…"],
    [85, "كتابة تقارير البحوث…"],
    [160, "دمج التقارير في جواب واحد…"],
    [250, "التوفيق بين التقارير…"],
    [330, "توثيق المراجع…"],
    [409, "تلخيص الإجابة للمحادثة"],
  ],
  extras: [
    [0, "اكتمل 0 من 3"],
    [115, "اكتمل 1 من 3"],
    [138, "اكتمل 2 من 3"],
    [160, "اكتمل 3 من 3"],
  ],
  rows: [
    { label: "يخطّط: 3 أبحاث لخيوط قضيتك", from: 0, to: 0 },
    { label: "يبحث: 3 أبحاث عميقة معاً", from: 0, to: 160 },
    { label: "يدمج التقارير في تقرير واحد", from: 160, to: 409 },
    { label: "يكتب", from: 409, to: 431 },
  ],
  srText:
    "إعادة لبحث شامل حقيقي: خطة من 3 أبحاث عميقة تعمل معاً واكتملت خلال دقيقتين وأربعين ثانية، ثم دمج تقاريرها في تقرير واحد، واكتمل كله في نحو سبع دقائق.",
  caption: "إعادة مُسرَّعة لبحث شامل حقيقي — الأوقات على البطاقة من سجلّه الفعلي.",
};

const SEARCHES = [
  {
    n: 1,
    title: "مخرج الطعن وميعاده وشرط التظلم المسبق",
    threads: [1, 2],
    refs: 16,
    excerpt:
      "لا يمنع وصف القرار نفسه بأنه «نهائياً واجب النفاذ» من الاستئناف؛ فهو بيان بقابلية التنفيذ لا حصانة من الطعن.",
  },
  {
    n: 2,
    title: "صحة غرامة التسجيل: التكييف والإثبات والميعاد",
    threads: [3, 4, 5],
    refs: 35,
    excerpt:
      "القرار بنى الميعاد على تاريخين متناقضين (20 ديسمبر 2017 و20 ديسمبر 2018) كلاهما سابق لتاريخ البيع نفسه، بدلاً من قاعدة الثلاثين يوماً من نهاية الشهر.",
  },
  {
    n: 3,
    title: "غرامتا الإقرار والسداد: الاحتساب وأسباب الإعفاء",
    threads: [6, 7],
    refs: 32,
    excerpt:
      "أخصب أوجه الاعتراض في هذا القرار هو المبلغ الأصغر (6,900 ريال): لم يبيّن القرار النسبة التي طبّقها داخل نطاق 5%–25%، ولا عدد الأشهر المحسوبة في غرامة السداد.",
  },
] as const;

/** The merged report's «الخلاصة» — its ranking, trimmed. */
const MERGED_RANKING = [
  "قصور تسبيب غرامتي الإقرار والسداد (6,900 ريال): لا بيان للنسبة ولا لعدد الأشهر ولا لعناصر المبلغ.",
  "قيام غرامة التسجيل على استنباط قيمة التوريدات (460,000 ريال) من إشعار سداد لا يثبت قيمة البيع.",
  "تعارض ميعاد التسجيل في القرار بين 20 ديسمبر 2017 و20 ديسمبر 2018، وكلاهما سابق لتاريخ البيع.",
  "تكييف بيع فرد أرضه مرة واحدة كنشاط اقتصادي — وهو أضعفها.",
] as const;

const MERGED_OPPONENT =
  "أن 23,000 ريال سُدّدت بإشعار صادر عن موكلكم نفسه ولم ينكره، ومبدأ صحة القرار الإداري، وقاعدة «الجهل بالنظام لا يعذر به»، والدفع بعدم تقديم طلب مراجعة مسبق.";

const STATE_ORDER: readonly ExtendedAngleState[] = [
  "supported",
  "answered",
  "open",
  "against",
  "not_researched",
];

/** The merged report's verdict pills — the same colours as in the app. */
const STATE_PILL: Record<ExtendedAngleState, string> = {
  supported: "bg-thread-mauve-solid text-thread-mauve-solid-fg",
  answered: "bg-thread-mauve text-thread-mauve-ink",
  open: "bg-thread-sky text-thread-sky-ink",
  against: "bg-thread-sky-solid text-thread-sky-solid-fg",
  not_researched: "bg-muted text-muted-foreground",
};

// ---------------------------------------------------------------------------
// Costs — measured figures, see the header comment before changing any.
// ---------------------------------------------------------------------------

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

const COST_ROWS: readonly CostRow[] = [
  {
    icon: ScanText,
    label: "قراءة المستند",
    cost: "من رصيد الصفحات",
    note: "تُحسب صفحات المستند من رصيد الصفحات في باقتك، لا من النقاط.",
  },
  {
    icon: LayoutList,
    label: "تجهيز المستند",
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
    note: "تبدأ كلفته من بدء البحث، ولا يدخل فيها تجهيز المستند ولا الخيوط — تلك حُسبت مرة واحدة عند رفعه. وتتفاوت بحسب عدد الأبحاث العميقة: كلما كثرت الخيوط في مستنداتك كثرت الأبحاث وزادت الكلفة. ويعرض عليك ريحان كلفته تقديراً قبل أن يبدأ، وأنت تختار.",
    emphasis: true,
  },
  {
    icon: FileText,
    label: "فتح الموضع من مستندك",
    cost: "لا يُخصم من النقاط",
    note: "الأرقام البنفسجية تفتح النص من مستندك دون كلفة.",
    fileRef: true,
  },
] as const;

// ---------------------------------------------------------------------------
// Small pieces
// ---------------------------------------------------------------------------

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

/** A thread's number — a small circle in its kind's colour. */
function ThreadNumber({ n, kind }: { n: number; kind: AngleKind }) {
  return (
    <span
      className={cn(
        "flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-bold tabular-nums",
        ANGLE_KIND_STYLE[kind].solid,
      )}
    >
      {n}
    </span>
  );
}

function KindPill({ kind }: { kind: AngleKind }) {
  return (
    <span
      className={cn(
        "shrink-0 whitespace-nowrap rounded-full px-2.5 text-xs font-semibold leading-6",
        ANGLE_KIND_STYLE[kind].soft,
      )}
    >
      {ANGLE_KIND_LABELS[kind]}
    </span>
  );
}

function threadByNumber(n: number): ExampleThread {
  const thread = THREADS.find((t) => t.n === n);
  if (!thread) throw new Error(`unknown example thread ${n}`);
  return thread;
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

function VerdictRow({ thread }: { thread: ExampleThread }) {
  return (
    <li className="grid gap-1 rounded-lg border border-border bg-card px-3 py-2.5">
      <div className="flex items-start gap-2">
        <span
          className={cn(
            "shrink-0 whitespace-nowrap rounded-full px-2.5 text-xs font-semibold leading-6",
            STATE_PILL[thread.state],
          )}
        >
          {EXTENDED_ANGLE_STATE_LABELS[thread.state]}
        </span>
        <span className="min-w-0 flex-1 text-sm font-semibold leading-6 text-foreground">
          {thread.title}
        </span>
      </div>
      <p className="text-xs leading-6 text-muted-foreground">{thread.verdict}</p>
    </li>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export function ComprehensiveSearchView() {
  const featured = threadByNumber(FEATURED_THREAD.n);
  // Each group settled-first, as the report reads: ثابت → له ردّ → مفتوح → ضده.
  const byState = (a: ExampleThread, b: ExampleThread) =>
    STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state);
  const mine = THREADS.filter((t) => t.kind !== "answer").sort(byState);
  const theirs = THREADS.filter((t) => t.kind === "answer").sort(byState);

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
            نقدّم لكم «البحث الشامل» — أقوى بثلاثة أضعاف من البحث العميق.
          </p>
          <p className="mx-auto mt-3 max-w-2xl text-base leading-relaxed text-muted-foreground">
            ترفع مستندات قضيتك، فيستخرج منها ريحان «الخيوط»: الحجج التي تقوم
            عليها قضيتك، لك وعليك. ثم يبحث لكل خيط بحثاً عميقاً في الأنظمة
            والأحكام والقرارات، ويجمع «البحث الشامل» تقارير تلك الأبحاث في
            تقرير واحد متكامل.
          </p>
          <div className="mt-10">
            <SearchReplay script={SHAMIL_REPLAY} />
          </div>
        </div>
      </section>

      {/* The flow at a glance + the example */}
      <section className="mx-auto max-w-5xl px-4 py-16 sm:py-20">
        <div className="mx-auto max-w-2xl text-center">
          <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            من مستنداتك إلى تقرير واحد
          </h2>
        </div>
        <ol className="mx-auto mt-10 flex max-w-sm flex-col items-stretch gap-2 md:max-w-4xl md:flex-row md:items-center">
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

        <div className="mx-auto mt-12 max-w-2xl rounded-2xl border border-primary/30 bg-primary/5 p-5 sm:p-6">
          <div className="flex items-center gap-2 text-xs font-semibold text-primary">
            <FileText aria-hidden="true" className="h-4 w-4" />
            المثال في هذه الصفحة
          </div>
          <h3 className="mt-2 text-base font-bold leading-7 text-foreground">
            قرار لجنة الفصل في مخالفات ومنازعات ضريبة القيمة المضافة{" "}
            <span
              dir="ltr"
              style={{ unicodeBidi: "isolate" }}
              className="font-semibold tabular-nums text-muted-foreground"
            >
              VD-2020-91
            </span>
          </h3>
          <p className="mt-2 text-sm leading-7 text-muted-foreground">
            فرد باع أرضاً دون أن يسجّل في ضريبة القيمة المضافة، فغُرّم 10,000
            ريال لتأخر التسجيل و6,900 ريال لتأخر الإقرار والسداد، وردّت اللجنة
            اعتراضه. أُرفق القرار، وطُلب من ريحان: نقاط الاعتراض عليه، وقوة كل
            نقطة.
          </p>
          <p className="mt-3 text-xs leading-6 text-muted-foreground">
            قرار منشور والأسماء فيه مجهّلة. كل ما في الأمثلة أدناه من نتائج
            ريحان الفعلية على هذا القرار، مختصراً.
          </p>
        </div>
      </section>

      {/* 1 — Threads */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-4xl px-4 py-16 sm:py-20">
          <StepHeading
            step={1}
            title="الخيوط: حجج قضيتك، لك وعليك"
            cost="≈ 1.5–2 نقطة"
          >
            <p>
              يقرأ ريحان مستنداتك ويستخرج منها الخيوط. كل خيط حجة تقوم على
              مواضع بعينها من مستندك: لمن تخدم، وما قوتها، وما يضعفها، وما
              السؤال القانوني الذي تحتاج أن يُبحث.
            </p>
          </StepHeading>

          <ul className="mx-auto mt-8 flex max-w-2xl flex-wrap items-center justify-center gap-x-5 gap-y-2">
            {(["strengthen", "attack", "answer"] as const).map((kind) => (
              <li key={kind} className="flex items-center gap-2 text-xs text-muted-foreground">
                <KindPill kind={kind} />
                {ANGLE_KIND_HINTS[kind]}
              </li>
            ))}
          </ul>

          <div className="mt-8 grid gap-5 lg:grid-cols-2">
            {/* The seven threads */}
            <div className="rounded-2xl border border-border bg-card p-4 shadow-sm sm:p-5">
              <div className="flex items-center gap-2 border-b border-border pb-3 text-sm font-bold text-foreground">
                <Waypoints className="h-4 w-4 text-primary" />
                خيوط القرار
                <span className="font-normal tabular-nums text-muted-foreground">
                  {THREADS.length}
                </span>
              </div>
              <ul className="mt-3 space-y-2">
                {THREADS.map((t) => (
                  <li
                    key={t.n}
                    className={cn(
                      "flex items-start gap-2.5 rounded-lg border border-border bg-muted/30 px-3 py-2",
                      t.n === featured.n && "ring-2 ring-inset",
                      t.n === featured.n && ANGLE_KIND_STYLE[t.kind].ring,
                    )}
                  >
                    <ThreadNumber n={t.n} kind={t.kind} />
                    <span className="min-w-0 flex-1 text-sm font-semibold leading-6 text-foreground">
                      {t.title}
                    </span>
                    <span className="shrink-0 text-xs leading-6 text-muted-foreground">
                      {ANGLE_STRENGTH_LABELS[t.strength]}
                    </span>
                  </li>
                ))}
              </ul>
            </div>

            {/* One thread, opened */}
            <div
              className={cn(
                "rounded-2xl border border-border border-s-4 bg-card p-5 shadow-sm",
                ANGLE_KIND_STYLE[featured.kind].edge,
              )}
            >
              <div className="flex items-start gap-2.5">
                <ThreadNumber n={featured.n} kind={featured.kind} />
                <h3 className="min-w-0 flex-1 text-base font-bold leading-7 text-foreground">
                  {featured.title}
                </h3>
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5">
                <KindPill kind={featured.kind} />
                <span className="rounded-full border border-border px-2.5 text-xs leading-6 text-muted-foreground">
                  القوة: {ANGLE_STRENGTH_LABELS[featured.strength]}
                </span>
              </div>
              <dl className="mt-4 space-y-3 text-sm leading-7">
                <div>
                  <dt className="text-xs font-semibold text-foreground">الحجة</dt>
                  <dd className="text-muted-foreground">{FEATURED_THREAD.argument}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold text-foreground">ما يضعفها</dt>
                  <dd className="text-muted-foreground">{FEATURED_THREAD.weakness}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold text-foreground">السؤال الذي يُبحث</dt>
                  <dd className="text-muted-foreground">{FEATURED_THREAD.question}</dd>
                </div>
                <div>
                  <dt className="text-xs font-semibold text-foreground">مواضعها في القرار</dt>
                  <dd className="mt-1 flex flex-wrap gap-1.5">
                    {FEATURED_THREAD.places.map((p) => (
                      <SectionSquare key={p} n={p} />
                    ))}
                  </dd>
                </div>
              </dl>
            </div>
          </div>
        </div>
      </section>

      {/* 2 — Deep search */}
      <section className="border-t border-border">
        <div className="mx-auto max-w-5xl px-4 py-16 sm:py-20">
          <StepHeading
            step={2}
            title="البحث العميق: بحث لكل خيط"
            cost="5–10 نقاط للبحث"
          >
            <p>
              كل بحث عميق يأخذ خيطاً من الخيوط، فيبحث لسؤاله في الأنظمة
              والأحكام والقرارات، ويكتب تقريره بمراجع موثّقة من مصادرها الرسمية.
              والخيوط التي تدور على مسألة واحدة يجمعها بحث واحد، والأبحاث تعمل
              في وقت واحد.
            </p>
          </StepHeading>

          <ul className="mx-auto mt-8 grid max-w-3xl gap-3 sm:grid-cols-3">
            {DEEP_SEARCH_SCOPES.map((scope) => {
              const Icon = scope.icon;
              return (
                <li
                  key={scope.label}
                  className="flex items-center justify-center gap-2 rounded-xl border border-border bg-card p-3 text-sm font-semibold text-foreground"
                >
                  <Icon className="h-4 w-4 text-primary" />
                  {scope.label}
                </li>
              );
            })}
          </ul>

          <p className="mt-10 text-center text-sm font-semibold text-foreground">
            في المثال: سبعة خيوط، بحثتها ثلاثة أبحاث عميقة
          </p>
          <div className="mt-5 grid gap-5 lg:grid-cols-3">
            {SEARCHES.map((s) => (
              <article
                key={s.n}
                className="flex flex-col rounded-2xl border border-border bg-card p-5 shadow-sm"
              >
                <div className="flex items-center gap-2 text-xs font-semibold text-primary">
                  <Search aria-hidden="true" className="h-3.5 w-3.5" />
                  بحث عميق {s.n}
                </div>
                <h3 className="mt-2 text-base font-bold leading-7 text-foreground">
                  {s.title}
                </h3>
                <div className="mt-3 flex flex-wrap items-center gap-1.5">
                  <span className="text-xs text-muted-foreground">الخيوط:</span>
                  {s.threads.map((n) => (
                    <ThreadNumber key={n} n={n} kind={threadByNumber(n).kind} />
                  ))}
                </div>
                <blockquote className="mt-4 flex-1 border-s-2 border-primary/30 ps-3 text-sm leading-7 text-muted-foreground">
                  {s.excerpt}
                </blockquote>
                <div className="mt-4 flex items-center gap-2 border-t border-border pt-3 text-xs text-muted-foreground">
                  <BookOpenText aria-hidden="true" className="h-3.5 w-3.5 text-primary" />
                  <span className="tabular-nums">{s.refs}</span> مرجعاً
                </div>
              </article>
            ))}
          </div>
          <p className="mt-6 flex items-center justify-center gap-2 text-center text-sm leading-relaxed text-muted-foreground">
            <LibraryCitation n={3} />
            <span>رقم المرجع يفتح لك نص المادة أو الحكم من مصدره.</span>
          </p>
          <p className="mt-3 text-center text-sm">
            <Link
              href="/learn/deep-search"
              className="inline-flex items-center gap-1 font-semibold text-primary underline-offset-4 hover:underline"
            >
              كيف يعمل البحث العميق؟
              <ArrowLeft aria-hidden="true" className="h-4 w-4" />
            </Link>
          </p>
        </div>
      </section>

      {/* 3 — Comprehensive search */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-5xl px-4 py-16 sm:py-20">
          <StepHeading
            step={3}
            title="البحث الشامل: تقرير واحد متكامل"
            cost="15–50 نقطة"
          >
            <p>
              يجمع «البحث الشامل» تقارير الأبحاث العميقة، ويبني عليها تقريراً
              واحداً متكاملاً: يرتّب نقاطك من الأقوى إلى الأضعف، ويضع أمامك أقوى
              ما لدى خصمك، ويبيّن ما آل إليه كل خيط بعد البحث.
            </p>
          </StepHeading>

          {/* Reports → one report */}
          <div className="mx-auto mt-10 flex max-w-3xl flex-col items-center gap-3">
            <ul className="flex flex-wrap justify-center gap-2">
              {SEARCHES.map((s) => (
                <li
                  key={s.n}
                  className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1 text-xs text-foreground"
                >
                  <Search aria-hidden="true" className="h-3 w-3 text-primary" />
                  بحث {s.n}
                </li>
              ))}
            </ul>
            <ArrowDown aria-hidden="true" className="h-4 w-4 text-primary/70" />
          </div>

          <article className="mx-auto mt-3 max-w-3xl rounded-2xl border border-primary/40 bg-card p-5 shadow-md sm:p-6">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-primary px-2.5 text-xs font-semibold leading-6 text-primary-foreground">
                <Layers aria-hidden="true" className="h-3 w-3" />
                بحث شامل
              </span>
              <span className="text-xs text-muted-foreground">
                مبني على <span className="tabular-nums">3</span> أبحاث ·{" "}
                <span className="tabular-nums">77</span> مرجعاً
              </span>
            </div>
            <h3 className="mt-3 text-lg font-bold leading-8 text-foreground">
              نقاط الاعتراض على قرار لجنة الفصل الضريبية ومواطن القوة والضعف
            </h3>

            <div className="mt-4 border-t border-border pt-4">
              <div className="text-sm font-bold text-foreground">الخلاصة</div>
              <p className="mt-2 text-sm leading-7 text-muted-foreground">
                ردّ القرار اعتراض موكلكم وثبّت 16,900 ريال{" "}
                <SectionSquare n={24} />. وأقوى نقاط الاعتراض على هذا الترتيب:
              </p>
              <ol className="mt-2 space-y-1.5">
                {MERGED_RANKING.map((point, i) => (
                  <li key={point} className="flex items-start gap-2 text-sm leading-7 text-foreground">
                    <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-bold tabular-nums text-primary">
                      {i + 1}
                    </span>
                    <span className="min-w-0 flex-1">{point}</span>
                  </li>
                ))}
              </ol>
              <p className="mt-3 text-sm leading-7 text-muted-foreground">
                ويسبق ذلك كله الميعاد: مدة الاستئناف انقضت، فالمسار العملي اليوم
                التماس إعادة النظر بأحد أسبابه المحددة.
              </p>
              <p className="mt-2 text-sm leading-7 text-muted-foreground">
                <b className="text-foreground">وأقوى ما لدى الخصم:</b>{" "}
                {MERGED_OPPONENT}
              </p>
            </div>

            <div className="mt-5 border-t border-border pt-4">
              <div className="text-sm font-bold text-foreground">
                ما آل إليه كل خيط
              </div>
              <div className="mt-3 grid gap-4 md:grid-cols-2">
                <div className="rounded-xl border border-thread-mauve-line/30 bg-thread-mauve/45 p-3 dark:bg-thread-mauve/25">
                  <div className="mb-2 flex items-center gap-2 text-sm font-bold text-thread-mauve-ink">
                    <ShieldCheck aria-hidden="true" className="h-4 w-4" />
                    نقاط قوتك
                  </div>
                  <ul className="space-y-2">
                    {mine.map((t) => (
                      <VerdictRow key={t.n} thread={t} />
                    ))}
                  </ul>
                </div>
                <div className="rounded-xl border border-thread-sky-line/35 bg-thread-sky/45 p-3 dark:bg-thread-sky/25">
                  <div className="mb-2 flex items-center gap-2 text-sm font-bold text-thread-sky-ink">
                    <ShieldAlert aria-hidden="true" className="h-4 w-4" />
                    نقاط الخصم وما يجب الرد عليه
                  </div>
                  <ul className="space-y-2">
                    {theirs.map((t) => (
                      <VerdictRow key={t.n} thread={t} />
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          </article>

          <ul className="mx-auto mt-8 grid max-w-3xl gap-3 sm:grid-cols-2">
            <li className="flex items-start gap-3 rounded-xl border border-border bg-card p-4">
              <SectionSquare n={24} />
              <p className="text-sm leading-relaxed text-muted-foreground">
                <b className="text-foreground">موضع من مستندك</b> — يفتح النص
                كما ورد في مستندك.
              </p>
            </li>
            <li className="flex items-start gap-3 rounded-xl border border-border bg-card p-4">
              <LibraryCitation n={22} />
              <p className="text-sm leading-relaxed text-muted-foreground">
                <b className="text-foreground">مرجع من المكتبة القانونية</b> —
                يفتح النص الرسمي للمادة أو الحكم.
              </p>
            </li>
          </ul>
          <p className="mx-auto mt-4 max-w-3xl text-center text-sm leading-relaxed text-muted-foreground">
            وتبقى تقارير الأبحاث العميقة محفوظة تحته، تعود إلى أيٍّ منها متى
            شئت.
          </p>
        </div>
      </section>

      {/* What each step costs — measured figures (header comment) */}
      <section className="border-t border-border">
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
