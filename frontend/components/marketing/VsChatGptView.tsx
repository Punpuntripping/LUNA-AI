import Link from "next/link";
import { Library, PenLine, ScanText, ShieldCheck } from "lucide-react";
import { ComparisonSection } from "@/components/landing/ComparisonSection";
import type { ComparisonRow } from "@/components/landing/content";
import { StoreAppsCard } from "@/components/learn/campaign/CampaignBlocks";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/**
 * «ريحان مقابل ChatGPT» — the head-to-head page in the «عن ريحان» menu, and
 * since 2026-12-20 the landing page of a paid X ad: a chat tool writes an
 * article wrong even when handed its number and link; close «ريحان، مصمم
 * للأنظمة السعودية». So the page LEADS with the one thing a reader can check
 * in the app: an article Rayhan cites carries an [n], and tapping it opens
 * «عرض المصدر» with the article's own text (ReferencePanel → the regulation
 * chunk / `article_full` view, never our commentary — source_viewer.py).
 *
 * CLAIMS — checked on master 2026-12-20; re-check before editing:
 *   - Article citations only. A ruling's [n] opens its ملخص, a whole نظام's
 *     opens a summary, and every reveal spends the plan's source allowance
 *     (free: 10 per period). Never «كل رقم» / «كل مصدر».
 *   - «فتح المصدر الرسمي» shows only when the row has an official URL. Never
 *     «كل استشهاد مرفق برابطه الرسمي».
 *   - الكاتب is paid plans only (shared/quota PAID_FEATURE_*); القضايا is off
 *     (lib/features.ts CASES_ENABLED). Never «سير عمل القضية».
 *   - No OCR accuracy figure (nothing measured one), no «بلا هلوسة» or «لا
 *     يخترع» (absolutes the product cannot promise).
 *   - The others column is headed «ChatGPT وأمثالها»: hedge every line about
 *     it, and no invented ChatGPT answers or screenshots.
 *
 * COUNTS — live production rows on 2026-12-20, rounded DOWN:
 *   cases 37,935 (37,138 searchable via case_topics) → «+37,000»
 *   regulations_v2 in force (in_force 2,745 + in_force_amended 195) = 2,940
 *     of 3,982; the rest are drafts, consultations and cancelled
 *     → «+2,900» / «قرابة 3 آلاف نظام ولائحة سارية»
 *   circulars 1,844 → «+1,800»
 * Not the landing's HERO_TRUST / COMPARISON (2026-10-01 numbers, drafts
 * counted). Re-count before changing a digit; never round up. Western digits
 * with a baseline comma, never the Arabic separator U+066C (it sits raised).
 */

const TRUST: readonly { value: string; label: string }[] = [
  { value: "+2,900", label: "نظام ولائحة سارية" },
  { value: "+37,000", label: "حكم قضائي" },
  { value: "+1,800", label: "تعميم رسمي" },
];

/** The head-to-head table's rows — same dimensions as the landing's. */
const ROWS: readonly ComparisonRow[] = [
  {
    icon: ShieldCheck,
    dimension: "نص المادة ورقمها",
    rayhan:
      "المادة التي يستشهد بها تحمل رقماً في الجواب، تضغطه فيفتح لك نصها كما هو في النظام.",
    others: "قد تكتب المادة برقم أو نص غير صحيح، ويبقى التحقق منها عليك.",
  },
  {
    icon: Library,
    dimension: "تغطية الأنظمة السعودية",
    rayhan:
      "قرابة 3 آلاف نظام ولائحة سارية، وأكثر من 37 ألف حكم قضائي، وأكثر من 1,800 تعميم.",
    others:
      "ليست لها مكتبة مخصّصة للأنظمة والأحكام السعودية، وقد تغيب عنها الأنظمة الأقل شهرة.",
  },
  {
    icon: PenLine,
    dimension: "التخصّص لعمل المحامي",
    rayhan:
      "وكيل بحث ووكيل صياغة متخصّصان، مع إمكانية إضافة قوالبك الخاصة.",
    others: "أداة عامة لا تستهدف احتياجات المحامي ولا سير عمله.",
  },
  {
    icon: ScanText,
    dimension: "استخراج بيانات المستندات",
    rayhan:
      "يستخرج الأسماء والأرقام من مستنداتك، ومنها الملفات الممسوحة ضوئياً (OCR).",
    others:
      "تقرأ المستند، لكنها لا تبحث له في مكتبة مخصّصة للأنظمة والأحكام السعودية.",
  },
];

interface Highlight {
  icon: typeof ShieldCheck;
  title: string;
  body: string;
}

const HIGHLIGHTS: Highlight[] = [
  {
    icon: ShieldCheck,
    title: "نص المادة كما هو في النظام",
    body: "حين يستشهد ريحان بمادة نظامية يضع بجانبها رقماً، تضغطه فيفتح لك نص المادة كما هو في النظام، فتتحقق منها بنفسك قبل أن تبني عليها. أما الأدوات العامة فقد تكتب المادة برقم أو نص غير صحيح.",
  },
  {
    icon: Library,
    title: "تغطية المصادر السعودية",
    body: "قرابة 3 آلاف نظام ولائحة سارية، وأكثر من 37 ألف حكم قضائي، وأكثر من 1,800 تعميم رسمي — لا نظام العمل الشهير وحده.",
  },
  {
    icon: PenLine,
    title: "مبنيّ لعمل المحامي",
    body: "وكيل بحث ووكيل صياغة متخصّصان، مع قوالبك الخاصة — لا محادثة عامة لا تعرف احتياج المحامي. والصياغة متاحة في الباقات المدفوعة.",
  },
  {
    icon: ScanText,
    title: "يقرأ مستنداتك",
    body: "يستخرج الأسماء والأرقام من مستنداتك، ومنها الملفات الممسوحة ضوئياً عبر تقنية OCR، ويبني إجابته على ما يخص قضيتك.",
  },
];

export function VsChatGptView() {
  return (
    <main>
      {/* Hero */}
      <section className="border-b border-border/60 bg-muted/20">
        <div className="mx-auto max-w-3xl px-4 py-16 text-center sm:py-20">
          <span className="inline-flex items-center rounded-full border border-primary/30 bg-primary/5 px-3 py-1 text-xs font-medium text-primary">
            ريحان مقابل ChatGPT
          </span>
          <h1 className="mt-5 text-3xl font-bold leading-tight tracking-tight text-foreground sm:text-4xl">
            لماذا لا تكفي الأدوات العامة للعمل القانوني السعودي؟
          </h1>
          {/* The ad's point, first: the article as the law has it, one tap away. */}
          <p className="mx-auto mt-4 max-w-2xl text-base leading-relaxed text-muted-foreground">
            قد تكتب الأدوات العامة المادة النظامية برقم أو نص غير صحيح، ولو
            أعطيتها رقم المادة ورابطها. أما ريحان فحين يستشهد بمادة يضع بجانبها
            رقماً،{" "}
            <span className="font-semibold text-foreground">
              تضغطه فيفتح لك نص المادة كما هو في النظام
            </span>
            ، فتتحقق منها بنفسك.
          </p>

          {/* Corpus scale — the moat, front-loaded */}
          <div className="mx-auto mt-8 flex max-w-lg flex-wrap items-center justify-center gap-x-8 gap-y-3">
            {TRUST.map((stat) => (
              <div key={stat.label} className="text-center">
                <div className="text-2xl font-bold tabular-nums text-foreground">
                  {stat.value}
                </div>
                <div className="text-xs text-muted-foreground">
                  {stat.label}
                </div>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* The head-to-head table — the landing's component, this page's rows */}
      <ComparisonSection rows={ROWS} />

      {/* Why the difference matters, one card per dimension */}
      <section className="border-t border-border bg-muted/20">
        <div className="mx-auto max-w-5xl px-4 py-16 sm:py-20">
          <div className="mx-auto max-w-2xl text-center">
            <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              الفرق العملي حين تسأل ريحان
            </h2>
            <p className="mt-3 text-base leading-relaxed text-muted-foreground">
              نفس السؤال، لكن الإجابة مبنية على مصادر رسمية تتحقق منها بنفسك قبل
              أن تستشهد بها أمام الجهة أو المحكمة.
            </p>
          </div>

          <div className="mt-10 grid gap-5 sm:grid-cols-2">
            {HIGHLIGHTS.map((item) => {
              const Icon = item.icon;
              return (
                <div
                  key={item.title}
                  className="rounded-2xl border border-border bg-card p-6 shadow-sm"
                >
                  <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
                    <Icon className="h-5 w-5" />
                  </div>
                  <h3 className="mt-4 text-base font-bold text-foreground">
                    {item.title}
                  </h3>
                  <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
                    {item.body}
                  </p>
                </div>
              );
            })}
          </div>
        </div>
      </section>

      {/* CTA */}
      <section className="mx-auto max-w-3xl px-4 py-16 text-center sm:py-20">
        <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
          جرّب الفرق بنفسك
        </h2>
        <p className="mx-auto mt-3 max-w-xl text-base leading-relaxed text-muted-foreground">
          ريحان مصمَّم للأنظمة السعودية: اطرح سؤالك القانوني، ثم اضغط الرقم
          بجانب المادة في الجواب لتقرأ نصها كما هو في النظام.
        </p>
        <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
          <Link
            href="/login"
            className={cn(
              buttonVariants({ size: "lg" }),
              "text-sm font-semibold",
            )}
          >
            جرّب ريحان مجاناً
          </Link>
          <Link
            href="/about_us"
            className={cn(
              buttonVariants({ variant: "outline", size: "lg" }),
              "text-sm font-semibold",
            )}
          >
            تعرّف أكثر على ريحان
          </Link>
        </div>

        {/* The store apps — the same card the /learn campaign pages close on. */}
        <StoreAppsCard />
      </section>
    </main>
  );
}
