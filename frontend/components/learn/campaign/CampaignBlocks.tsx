import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import Link from "next/link";
import {
  ArrowDown,
  ArrowLeft,
  ArrowUpLeft,
  Building2,
  ChevronDown,
  Files,
  Filter,
  Gavel,
  Layers,
  ListChecks,
  PenLine,
  Scale,
  ScrollText,
  Search,
  Smartphone,
  Waypoints,
} from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { StoreBadges, type StoreSurface } from "@/components/install/StoreBadges";
import { DownloadQrTile } from "@/components/install/DownloadQrTile";
import { cn } from "@/lib/utils";

/**
 * The blocks of the X-campaign landing pages under /learn
 * (`/learn/commercial-disputes`, `/learn/contracting-real-estate`,
 * `/learn/execution-law`, `/learn/lawyer-cases`), laid out like
 * /learn/deep-search (owner 2026-12-19: "mimic deep-search"):
 *
 *   CampaignHero → SourcesSection → CardsSection (one per reader) →
 *   HowSection → ComprehensiveSection → ClosingSection
 *
 * A card may carry `compare` — an old text against a new one, both verbatim
 * from their official source (/learn/execution-law) — or `solution`: a
 * situation as the heading, then how Rayhan solves it, step by step
 * (/learn/lawyer-cases). A section may carry `answer`: the problem as its
 * heading, then what we built for it, above the cards.
 *
 * Each page owns its words and counts; the blocks own the look, plus the two
 * sections whose copy must read the same on every page (`HowSection`,
 * `ComprehensiveSection` — the latter is /learn/comprehensive-search's own
 * line, «أقوى بثلاثة أضعاف من البحث العميق»).
 *
 * Server components only. Icons are passed as Lucide components, so none of
 * these may be handed to a client component as props.
 */

export const SIGNUP_HREF = "/login";

// ---------------------------------------------------------------------------
// Small pieces
// ---------------------------------------------------------------------------

export function SectionHeading({
  eyebrow,
  title,
  children,
}: {
  eyebrow?: string;
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="mx-auto max-w-2xl text-center">
      {eyebrow && <p className="mb-2 text-sm font-semibold text-primary">{eyebrow}</p>}
      <h2 className="text-2xl font-bold tracking-tight text-foreground sm:text-3xl">{title}</h2>
      {children && (
        <div className="mt-3 text-base leading-relaxed text-muted-foreground">{children}</div>
      )}
    </div>
  );
}

/** A source a card draws on, in the reference panel's colours. */
export type ChipKind = "law" | "judgments" | "service";

export interface SourceChipData {
  kind: ChipKind;
  name: string;
}

const CHIP_KIND: Record<ChipKind, { icon: LucideIcon; tint: string }> = {
  law: { icon: Scale, tint: "text-sky-600 dark:text-sky-400" },
  judgments: { icon: Gavel, tint: "text-amber-600 dark:text-amber-400" },
  service: { icon: Building2, tint: "text-emerald-600 dark:text-emerald-400" },
};

export function SourceChip({ kind, name }: SourceChipData) {
  const { icon: Icon, tint } = CHIP_KIND[kind];
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-muted/40 px-2.5 py-1 text-xs font-medium text-foreground/80">
      <Icon aria-hidden="true" className={cn("h-3.5 w-3.5", tint)} />
      {name}
    </span>
  );
}

/** Shorthand for a row of law chips. */
export function laws(...names: string[]): SourceChipData[] {
  return names.map((name) => ({ kind: "law", name }));
}

// ---------------------------------------------------------------------------
// Hero
// ---------------------------------------------------------------------------

export interface HeroButton {
  label: string;
  /** An in-page anchor, e.g. `#lawyers`. */
  href: string;
}

export interface HeroCount {
  value: string;
  label: string;
}

export function CampaignHero({
  badge,
  title,
  opening,
  sub,
  buttons,
  counts,
}: {
  badge: string;
  title: string;
  /** The readers' line, ending in the brand-coloured «ريحان لك.». */
  opening: ReactNode;
  sub: string;
  buttons: readonly HeroButton[];
  counts: readonly HeroCount[];
}) {
  return (
    <section className="border-b border-border/60 bg-muted/20">
      <div className="mx-auto max-w-4xl px-4 py-16 text-center sm:py-20">
        <span className="inline-flex items-center rounded-full border border-primary/30 bg-primary/5 px-3 py-1 text-xs font-medium text-primary">
          {badge}
        </span>
        <h1 className="mt-5 text-3xl font-bold leading-tight tracking-tight text-foreground sm:text-4xl">
          {title}
        </h1>
        <p className="mx-auto mt-5 max-w-3xl text-balance text-lg font-semibold leading-relaxed text-foreground sm:text-xl">
          {opening}
        </p>
        <p className="mx-auto mt-3 max-w-2xl text-base leading-relaxed text-muted-foreground">
          {sub}
        </p>

        <div className="mt-8 flex flex-col items-center justify-center gap-3 sm:flex-row">
          {buttons.map((b) => (
            <a
              key={b.href}
              href={b.href}
              className={cn(
                buttonVariants({ size: "lg" }),
                "w-full gap-2 text-sm font-semibold sm:w-auto sm:min-w-40",
              )}
            >
              {b.label}
              <ChevronDown aria-hidden="true" className="h-4 w-4" />
            </a>
          ))}
        </div>
        <Link
          href={SIGNUP_HREF}
          className="mt-4 inline-block text-sm font-semibold text-primary underline-offset-4 hover:underline"
        >
          جرّبه مجاناً
        </Link>

        <dl
          className={cn(
            "mx-auto mt-10 grid max-w-2xl gap-3",
            counts.length === 3 ? "grid-cols-3" : "grid-cols-2",
          )}
        >
          {counts.map((c) => (
            <div key={c.label} className="rounded-xl border border-border bg-card px-3 py-4 text-center">
              <dt className="text-2xl font-bold tabular-nums text-foreground sm:text-3xl">{c.value}</dt>
              <dd className="mt-1 text-xs leading-5 text-muted-foreground sm:text-sm">{c.label}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// The sources — /learn/deep-search's five cards, narrowed to the page's field.
// ---------------------------------------------------------------------------

export interface SourceCard {
  icon: LucideIcon;
  /** The reference panel's colour for this kind (as on /learn/deep-search). */
  tint: string;
  name: string;
  count: string;
  unit: string;
  body: string;
  /** Library pages behind the count. One → «تصفّحها في المكتبة»; several →
   *  one link each, so a reader can add the count up themselves. */
  links: readonly { label: string; href: string }[];
}

export function SourcesSection({
  id,
  title,
  cards,
  keyLaws,
}: {
  id: string;
  title: string;
  cards: readonly SourceCard[];
  keyLaws?: readonly string[];
}) {
  return (
    <section id={id} className="scroll-mt-20 mx-auto max-w-6xl px-4 py-16 sm:py-20">
      <SectionHeading title={title}>
        <p>
          يحدّد ريحان أيّ هذه المصادر يخدم سؤالك ويبحث فيها، ثم لا يُبقي إلا ما
          يتصل بواقعتك.
        </p>
      </SectionHeading>
      <ul className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        {cards.map((source) => {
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
              <p className="mt-4 text-2xl font-bold tabular-nums text-foreground">{source.count}</p>
              <p className="text-xs font-medium text-muted-foreground">{source.unit}</p>
              <p className="mt-3 flex-1 text-sm leading-7 text-muted-foreground">{source.body}</p>
              {source.links.length === 1 ? (
                <Link
                  href={source.links[0].href}
                  className="mt-4 inline-flex items-center gap-1 text-xs font-semibold text-primary underline-offset-4 hover:underline"
                >
                  تصفّحها في المكتبة
                  <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5" />
                </Link>
              ) : (
                <div className="mt-4 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                  <span className="w-full text-xs text-muted-foreground">تصفّحها في المكتبة:</span>
                  {source.links.map((l) => (
                    <Link
                      key={l.href}
                      href={l.href}
                      className="text-xs font-semibold text-primary underline-offset-4 hover:underline"
                    >
                      {l.label}
                    </Link>
                  ))}
                </div>
              )}
            </li>
          );
        })}
      </ul>

      {keyLaws && keyLaws.length > 0 && (
        <div className="mt-10 text-center">
          <p className="text-sm font-semibold text-foreground">ومن أبرز الأنظمة السارية فيها</p>
          <div className="mt-3 flex flex-wrap justify-center gap-2">
            {keyLaws.map((name) => (
              <SourceChip key={name} kind="law" name={name} />
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// A reader's section — the ad hooks as cards. Every card with an `id` is an
// ad's landing anchor.
// ---------------------------------------------------------------------------

/** One side of a before/after card. */
export interface CompareSide {
  /** «قبل 28 أكتوبر 2026» / «من 28 أكتوبر 2026». */
  label: string;
  /** The document and article, e.g. «نظام التنفيذ (القديم) · المادة 46». */
  source: string;
  /** VERBATIM from the official source, «…» at every cut. Omit when the old
   *  text is silent on the point, and write `note` instead. */
  text?: string;
  /** Substrings of `text` to highlight (the new side only: a highlight on the
   *  old side would read as "this ended"). */
  marks?: readonly string[];
  /** Our words, shown without quotation marks — for an absence ("the list
   *  does not name …"), which no quote can show. */
  note?: string;
  /** The official page of the text, and its hostname for the link. */
  url: string;
  host: string;
}

/** One step of a card's `solution`: a lead in bold («تسأل ريحان:»,
 *  «من النظام:») and what Rayhan does or finds there. */
export interface SolutionStep {
  lead: string;
  text: string;
}

export interface CampaignCard {
  /** The ad's anchor, when an ad lands on this card — never rename. */
  id?: string;
  /** Shown above `hook` — «الموقف» on the situation → solution cards. */
  hookLabel?: string;
  /** The card's heading: the ad's hook word for word (dialect), or a
   *  situation in the landing voice. */
  hook: string;
  body?: string;
  /** Shown above `body` — «ما ينظر فيه ريحان» on the situation cards. */
  bodyLabel?: string;
  /** The old text against the new, between the hook and `body`. */
  compare?: { before: CompareSide; after: CompareSide };
  /** How Rayhan solves the situation in `hook`: numbered steps under
   *  `label` («كيف يحلّها ريحان»). */
  solution?: { label: string; steps: readonly SolutionStep[] };
  chips?: readonly SourceChipData[];
  /** A tinted line under the body (e.g. which plans carry a feature). */
  note?: string;
  link?: { label: string; href: string };
}

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function withMarks(text: string, marks?: readonly string[]): ReactNode {
  if (!marks || marks.length === 0) return text;
  const parts = text.split(new RegExp(`(${marks.map(escapeRegExp).join("|")})`, "g"));
  return parts.map((part, i) =>
    marks.includes(part) ? (
      <mark key={i} className="rounded bg-primary/15 px-0.5 font-semibold text-foreground">
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

function CompareBox({ side, current }: { side: CompareSide; current: boolean }) {
  return (
    <div
      className={cn(
        "rounded-xl border p-4",
        current ? "border-primary/60 bg-card shadow-sm" : "border-border bg-muted/40",
      )}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <p className={cn("text-xs font-bold", current ? "text-primary" : "text-muted-foreground")}>
          {side.label}
        </p>
        <p className="text-xs text-muted-foreground">{side.source}</p>
      </div>
      {side.text && (
        <p
          className={cn(
            "mt-2 text-sm leading-7",
            current ? "text-foreground" : "text-muted-foreground",
          )}
        >
          «{withMarks(side.text, side.marks)}»
        </p>
      )}
      {side.note && (
        <p className="mt-2 text-sm font-medium leading-7 text-muted-foreground">{side.note}</p>
      )}
      <a
        href={side.url}
        target="_blank"
        rel="noopener noreferrer"
        className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-muted-foreground underline-offset-4 hover:text-primary hover:underline"
      >
        المصدر: {side.host}
        <ArrowUpLeft aria-hidden="true" className="h-3.5 w-3.5" />
      </a>
    </div>
  );
}

/** A section's answer to the problem its heading states — «كيف بنينا ريحان
 *  لمواجهته» on /learn/lawyer-cases — shown between the heading and the cards. */
export interface SectionAnswer {
  label: string;
  body: string;
  links?: readonly { label: string; href: string }[];
}

function AnswerBox({ answer }: { answer: SectionAnswer }) {
  return (
    <div className="mx-auto mt-8 max-w-3xl rounded-2xl border border-primary/30 bg-primary/[0.04] p-6 sm:p-7">
      <p className="text-sm font-bold text-primary">{answer.label}</p>
      <p className="mt-2 text-base leading-8 text-foreground">{answer.body}</p>
      {answer.links && answer.links.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-2">
          {answer.links.map((l) => (
            <Link
              key={l.href}
              href={l.href}
              className="inline-flex items-center gap-1 text-sm font-semibold text-primary underline-offset-4 hover:underline"
            >
              {l.label}
              <ArrowLeft aria-hidden="true" className="h-4 w-4" />
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

export function CardsSection({
  id,
  eyebrow,
  title,
  intro,
  answer,
  cardsLabel,
  cards,
  columns = 2,
  muted = false,
}: {
  id: string;
  eyebrow?: string;
  title: string;
  intro?: string;
  answer?: SectionAnswer;
  /** A small heading over the cards, when `answer` sits above them. */
  cardsLabel?: string;
  cards: readonly CampaignCard[];
  columns?: 2 | 3;
  /** Shaded band, to alternate with the sections around it. */
  muted?: boolean;
}) {
  return (
    <section id={id} className={cn("scroll-mt-20", muted && "border-y border-border bg-muted/20")}>
      <div className="mx-auto max-w-6xl px-4 py-16 sm:py-20">
        <SectionHeading eyebrow={eyebrow} title={title}>
          {intro && <p>{intro}</p>}
        </SectionHeading>

        {answer && <AnswerBox answer={answer} />}

        {cardsLabel && cards.length > 0 && (
          <p className="mt-10 text-center text-sm font-semibold text-muted-foreground">
            {cardsLabel}
          </p>
        )}

        {cards.length > 0 && (
        <ul
          className={cn(
            "grid gap-4 sm:grid-cols-2",
            cardsLabel ? "mt-4" : "mt-10",
            columns === 3 && "lg:grid-cols-3",
          )}
        >
          {cards.map((card) => (
            <li
              key={card.hook}
              id={card.id}
              className="scroll-mt-20 flex flex-col rounded-2xl border border-border bg-card p-6 shadow-sm target:border-primary target:ring-2 target:ring-primary/30"
            >
              {card.hookLabel && (
                <p className="mb-1 text-xs font-semibold text-muted-foreground">{card.hookLabel}</p>
              )}
              <h3 className="text-lg font-bold leading-8 text-foreground">{card.hook}</h3>
              {card.compare && (
                <div className="mt-4 flex flex-col gap-2">
                  <CompareBox side={card.compare.before} current={false} />
                  <CompareBox side={card.compare.after} current />
                </div>
              )}
              {card.bodyLabel && (
                <p className="mt-3 text-xs font-semibold text-muted-foreground">{card.bodyLabel}</p>
              )}
              {card.body && (
                <p
                  className={cn(
                    "text-sm leading-7",
                    !card.solution && "flex-1",
                    card.bodyLabel ? "mt-1 text-foreground/90" : "mt-2 text-muted-foreground",
                  )}
                >
                  {card.body}
                </p>
              )}
              {card.solution && (
                <div className="mt-4 flex-1 border-t border-border pt-4">
                  <p className="text-xs font-bold text-primary">{card.solution.label}</p>
                  <ol className="mt-3 flex flex-col gap-3">
                    {card.solution.steps.map((step, i) => (
                      <li key={step.lead + step.text} className="flex gap-3">
                        <span
                          aria-hidden="true"
                          className="mt-1 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-bold text-primary"
                        >
                          {i + 1}
                        </span>
                        <p className="text-sm leading-7 text-foreground/90">
                          <span className="font-semibold text-foreground">{step.lead}</span>{" "}
                          {step.text}
                        </p>
                      </li>
                    ))}
                  </ol>
                </div>
              )}
              {card.chips && card.chips.length > 0 && (
                <div className="mt-4 flex flex-wrap gap-2">
                  {card.chips.map((chip) => (
                    <SourceChip key={`${chip.kind}-${chip.name}`} {...chip} />
                  ))}
                </div>
              )}
              {card.note && (
                <p className="mt-4 rounded-lg bg-primary/5 px-3 py-2 text-xs font-medium leading-6 text-primary">
                  {card.note}
                </p>
              )}
              {card.link && (
                <Link
                  href={card.link.href}
                  className="mt-4 inline-flex items-center gap-1 self-start text-sm font-semibold text-primary underline-offset-4 hover:underline"
                >
                  {card.link.label}
                  <ArrowLeft aria-hidden="true" className="h-4 w-4" />
                </Link>
              )}
            </li>
          ))}
        </ul>
        )}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// How Rayhan answers — the four verbs of /learn/deep-search.
// ---------------------------------------------------------------------------

const STEPS = [
  { icon: ListChecks, title: "يخطّط", body: "يفهم ما حدث، ويحدد ما يحتاج إلى بحث." },
  {
    icon: Search,
    title: "يبحث",
    body: "في الأنظمة واللوائح، وأحكام المحاكم، والتعاميم، والخدمات الحكومية.",
  },
  { icon: Filter, title: "يفلتر", body: "يُبقي ما يمسّ واقعتك." },
  {
    icon: PenLine,
    title: "يكتب",
    body: "جواباً منظماً في دقائق، كل نقطة فيه بمرجعها، وكل رقم يفتح لك النص الأصلي.",
  },
] as const;

export function HowSection({ field, muted = false }: { field: string; muted?: boolean }) {
  return (
    <section id="how" className={cn("scroll-mt-20", muted && "border-y border-border bg-muted/20")}>
      <div className="mx-auto max-w-6xl px-4 py-16 sm:py-20">
        <SectionHeading title="كيف يجيبك ريحان">
          <p>
            يخطّط، يبحث، يفلتر، يكتب —{" "}
            <Link
              href="/learn/deep-search"
              className="font-semibold text-primary underline-offset-4 hover:underline"
            >
              البحث العميق
            </Link>{" "}
            نفسه، على مصادر {field}.
          </p>
        </SectionHeading>
        <ol className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {STEPS.map((step, i) => {
            const Icon = step.icon;
            return (
              <li key={step.title} className="rounded-2xl border border-border bg-card p-5 shadow-sm">
                <div className="flex items-center gap-3">
                  <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-primary/10 text-sm font-bold tabular-nums text-primary">
                    {i + 1}
                  </span>
                  <Icon aria-hidden="true" className="h-5 w-5 text-primary" />
                  <h3 className="text-base font-bold text-foreground">{step.title}</h3>
                </div>
                <p className="mt-3 text-sm leading-7 text-muted-foreground">{step.body}</p>
              </li>
            );
          })}
        </ol>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// «البحث الشامل» — /learn/comprehensive-search's own words, in brief.
// Paid plans only: never put «مجاناً» in this section.
// ---------------------------------------------------------------------------

const SHAMIL_FLOW = [
  { icon: Files, title: "مستنداتك", caption: "كما ترفعها" },
  { icon: Waypoints, title: "الخيوط", caption: "حجج قضيتك، لك وعليك" },
  { icon: Layers, title: "الأبحاث العميقة", caption: "بحث لكل خيط" },
  { icon: ScrollText, title: "البحث الشامل", caption: "تقرير واحد متكامل" },
] as const;

export function ComprehensiveSection({
  eyebrow = "عندك مستندات قضية؟",
  muted = false,
}: {
  eyebrow?: string;
  muted?: boolean;
}) {
  return (
    <section
      id="comprehensive"
      className={cn("scroll-mt-20", muted && "border-y border-border bg-muted/20")}
    >
      <div className="mx-auto max-w-5xl px-4 py-16 sm:py-20">
        <SectionHeading eyebrow={eyebrow} title="البحث الشامل">
          <p className="text-lg font-semibold text-foreground">
            أقوى بثلاثة أضعاف من البحث العميق.
          </p>
          <p className="mt-3">
            ترفع مستندات قضيتك، فيستخرج منها ريحان «الخيوط»: الحجج التي تقوم
            عليها قضيتك، لك وعليك. ثم يبحث لكل خيط بحثاً عميقاً في الأنظمة
            والأحكام والقرارات، ويجمع تقارير تلك الأبحاث في تقرير واحد متكامل.
          </p>
        </SectionHeading>

        <ol className="mx-auto mt-10 flex max-w-sm flex-col items-stretch gap-2 md:max-w-4xl md:flex-row md:items-center">
          {SHAMIL_FLOW.map((node, i) => {
            const Icon = node.icon;
            const last = i === SHAMIL_FLOW.length - 1;
            return (
              <li key={node.title} className="flex flex-col items-center gap-2 md:flex-1 md:flex-row">
                <div
                  className={cn(
                    "flex w-full flex-col items-center rounded-2xl border bg-card p-4 text-center shadow-sm",
                    last ? "border-primary/40" : "border-border",
                  )}
                >
                  <div
                    className={cn(
                      "flex h-10 w-10 items-center justify-center rounded-lg",
                      last ? "bg-primary text-primary-foreground" : "bg-primary/10 text-primary",
                    )}
                  >
                    <Icon aria-hidden="true" className="h-5 w-5" />
                  </div>
                  <div className="mt-3 text-sm font-bold text-foreground">{node.title}</div>
                  <div className="mt-1 text-xs leading-5 text-muted-foreground">{node.caption}</div>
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

        <div className="mt-8 flex flex-col items-center gap-3 text-center">
          <p className="text-sm text-muted-foreground">
            متاح في باقات الاحترافية، والاحترافية بلس، والقصوى.
          </p>
          <Link
            href="/learn/comprehensive-search"
            className={cn(
              buttonVariants({ variant: "outline", size: "lg" }),
              "gap-2 text-sm font-semibold",
            )}
          >
            كيف يعمل البحث الشامل
            <ArrowLeft aria-hidden="true" className="h-4 w-4" />
          </Link>
        </div>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Closing call + the store apps.
// ---------------------------------------------------------------------------

/**
 * «ريحان على جوالك» — the store card under an ad landing page's closing call:
 * both badges (`app_store_click {surface: "campaign_page"}`, the event's `path`
 * tells the pages apart) and, on a desktop only, the /download QR. Also on
 * /vs-chatgpt, which takes the same paid X traffic, and under the landing's
 * closing call (`surface="landing"`) — the top bar there can be dismissed.
 */
export function StoreAppsCard({ surface = "campaign_page" }: { surface?: StoreSurface }) {
  return (
    <div className="mx-auto mt-10 flex max-w-xl flex-col items-center gap-5 rounded-2xl border border-border bg-card p-5 text-center sm:flex-row sm:justify-between sm:text-start">
      <div className="flex flex-col items-center gap-3 sm:items-start">
        <p className="flex items-center gap-2 text-sm font-bold text-foreground">
          <Smartphone aria-hidden="true" className="h-4 w-4 text-primary" />
          ريحان على جوالك
        </p>
        <p className="text-xs leading-6 text-muted-foreground">
          متاح على آيفون وأندرويد، بحسابك نفسه.
        </p>
        <StoreBadges surface={surface} className="justify-center gap-3 sm:justify-start" />
      </div>
      <DownloadQrTile size={96} className="app-os-other-only" />
    </div>
  );
}

export function ClosingSection({ headline, muted = false }: { headline: string; muted?: boolean }) {
  return (
    <section className={cn(muted ? "border-t border-border bg-muted/20" : "border-t border-border")}>
      <div className="mx-auto max-w-3xl px-4 py-16 text-center sm:py-20">
        <h2 className="text-balance text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
          {headline}
        </h2>
        <p className="mx-auto mt-3 max-w-xl text-base leading-relaxed text-muted-foreground">
          جوابك بمصادره، في دقائق.
        </p>
        <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
          <Link
            href={SIGNUP_HREF}
            className={cn(buttonVariants({ size: "lg" }), "gap-2 text-sm font-semibold")}
          >
            ابدأ مجاناً
            <ArrowLeft aria-hidden="true" className="h-4 w-4" />
          </Link>
        </div>

        <StoreAppsCard />
      </div>
    </section>
  );
}
