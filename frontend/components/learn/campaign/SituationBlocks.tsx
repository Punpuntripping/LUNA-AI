import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";
import Link from "next/link";
import {
  ArrowDown,
  ArrowLeft,
  ArrowUpLeft,
  Check,
  ChevronDown,
  FileText,
  Sparkles,
} from "lucide-react";
import {
  SIGNUP_HREF,
  SectionHeading,
  SourceChip,
  type HeroCount,
  type SourceChipData,
} from "@/components/learn/campaign/CampaignBlocks";
import { cn } from "@/lib/utils";

/**
 * Situation → solution blocks for the X-campaign pages under /learn
 * (owner 2026-12-21, /learn/contracting-real-estate: "not based on hooks, but
 * based on situation, solution style"). A reader finds their own situation,
 * told as a scene, and next to it what Rayhan gives them for it.
 *
 *   DoorsHero → SituationsSection (one per reader) → StorySection (one real
 *   conversation, step by step)
 *
 * They sit beside `CampaignBlocks` (sources, البحث الشامل, the closing call)
 * and reuse its chips and headings, so the pages still read as one family.
 *
 * Server components only. Icons are passed as Lucide components.
 */

// ---------------------------------------------------------------------------
// Hero — one door per reader instead of plain buttons.
// ---------------------------------------------------------------------------

export interface Door {
  /** An in-page anchor, e.g. `#contractors`. */
  href: string;
  icon: LucideIcon;
  title: string;
  sub: string;
  /** The situations behind the door, in a word or two each. */
  pains: readonly string[];
}

export function DoorsHero({
  badge,
  title,
  opening,
  sub,
  doors,
  counts,
}: {
  badge: string;
  title: string;
  opening: ReactNode;
  sub: string;
  doors: readonly Door[];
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

        <p className="mt-10 text-sm font-semibold text-foreground">من أنت؟</p>
        <div className="mx-auto mt-3 grid max-w-3xl gap-4 sm:grid-cols-2">
          {doors.map((door) => {
            const Icon = door.icon;
            return (
              <a
                key={door.href}
                href={door.href}
                className="group flex flex-col rounded-2xl border border-border bg-card p-5 text-start shadow-sm transition-colors hover:border-primary/50"
              >
                <span className="flex items-center gap-3">
                  <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
                    <Icon aria-hidden="true" className="h-6 w-6" />
                  </span>
                  <span className="text-lg font-bold text-foreground">{door.title}</span>
                </span>
                <span className="mt-3 text-sm leading-7 text-muted-foreground">{door.sub}</span>
                <span className="mt-3 flex flex-wrap gap-1.5">
                  {door.pains.map((pain) => (
                    <span
                      key={pain}
                      className="rounded-full border border-border bg-muted/40 px-2.5 py-0.5 text-xs text-foreground/80"
                    >
                      {pain}
                    </span>
                  ))}
                </span>
                <span className="mt-4 inline-flex items-center gap-1 text-sm font-semibold text-primary">
                  شاهد المواقف
                  <ChevronDown
                    aria-hidden="true"
                    className="h-4 w-4 transition-transform group-hover:translate-y-0.5"
                  />
                </span>
              </a>
            );
          })}
        </div>
        <Link
          href={SIGNUP_HREF}
          className="mt-5 inline-block text-sm font-semibold text-primary underline-offset-4 hover:underline"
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
// A quoted source — VERBATIM from the row it names, «…» at every cut.
// ---------------------------------------------------------------------------

export interface SourceQuote {
  kind: "law" | "judgment" | "service";
  text: string;
  /** «نظام المعاملات المدنية · المادة 171». */
  source: string;
  /** The library page of the source, when it has one. */
  href?: string;
}

const QUOTE_KIND: Record<SourceQuote["kind"], { label: string; accent: string }> = {
  law: { label: "من النظام", accent: "border-s-sky-500/70" },
  judgment: { label: "من الحكم", accent: "border-s-amber-500/70" },
  service: { label: "من دليل الخدمة", accent: "border-s-emerald-500/70" },
};

function QuoteFigure({ quote }: { quote: SourceQuote }) {
  const { label, accent } = QUOTE_KIND[quote.kind];
  return (
    <figure className={cn("mt-4 rounded-lg border-s-4 bg-muted/40 px-4 py-3", accent)}>
      <figcaption className="text-xs font-semibold text-muted-foreground">{label}</figcaption>
      <blockquote className="mt-1 text-sm leading-7 text-foreground">«{quote.text}»</blockquote>
      {quote.href ? (
        <Link
          href={quote.href}
          className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-muted-foreground underline-offset-4 hover:text-primary hover:underline"
        >
          {quote.source}
          <ArrowUpLeft aria-hidden="true" className="h-3.5 w-3.5" />
        </Link>
      ) : (
        <p className="mt-1 text-xs font-medium text-muted-foreground">{quote.source}</p>
      )}
    </figure>
  );
}

// ---------------------------------------------------------------------------
// A reader's section — situations, each with what Rayhan gives for it. Every
// situation with an `id` may be an ad's landing anchor: never rename one.
// ---------------------------------------------------------------------------

export interface Situation {
  /** The ad's anchor, when an ad lands here — never rename. */
  id?: string;
  /** Who is speaking or where they are: «مقاول باطن», «بعد السكن». */
  tag: string;
  /** The scene, in the reader's shoes. */
  situation: string;
  /** What Rayhan gives for it — only what a checked answer actually cited. */
  gives: readonly string[];
  quote?: SourceQuote;
  chips?: readonly SourceChipData[];
  link?: { label: string; href: string };
}

function SituationRow({ item, step }: { item: Situation; step?: number }) {
  return (
    <li
      id={item.id}
      className="scroll-mt-24 overflow-hidden rounded-2xl border border-border bg-card shadow-sm target:border-primary target:ring-2 target:ring-primary/30 md:grid md:grid-cols-[2fr_3fr]"
    >
      <div className="bg-muted/70 p-6 md:p-7">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-background px-2.5 py-0.5 text-xs font-semibold text-foreground/80 ring-1 ring-border">
            {step !== undefined && (
              <span className="flex h-4 w-4 items-center justify-center rounded-full bg-primary text-xs leading-none tabular-nums text-primary-foreground">
                {step}
              </span>
            )}
            {item.tag}
          </span>
          <span className="text-xs font-semibold text-muted-foreground">الموقف</span>
        </div>
        <p className="mt-3 text-lg font-bold leading-8 text-foreground">{item.situation}</p>
      </div>

      <div className="relative border-t border-border p-6 md:border-s md:border-t-0 md:p-7">
        <span
          aria-hidden="true"
          className="absolute -top-4 start-6 flex h-8 w-8 items-center justify-center rounded-full border border-primary/30 bg-card text-primary shadow-sm md:-start-4 md:top-1/2 md:-translate-y-1/2"
        >
          <ArrowDown className="h-4 w-4 md:hidden" />
          <ArrowLeft className="hidden h-4 w-4 md:block" />
        </span>
        <p className="flex items-center gap-1.5 text-xs font-bold text-primary">
          <Sparkles aria-hidden="true" className="h-3.5 w-3.5" />
          ما يعطيك ريحان
        </p>
        <ul className="mt-3 flex flex-col gap-1.5">
          {item.gives.map((g) => (
            <li key={g} className="flex gap-2 text-sm leading-7 text-foreground/90">
              <Check aria-hidden="true" className="mt-1.5 h-4 w-4 shrink-0 text-primary" />
              <span>{g}</span>
            </li>
          ))}
        </ul>
        {item.quote && <QuoteFigure quote={item.quote} />}
        {item.chips && item.chips.length > 0 && (
          <div className="mt-4 flex flex-wrap gap-2">
            {item.chips.map((chip) => (
              <SourceChip key={`${chip.kind}-${chip.name}`} {...chip} />
            ))}
          </div>
        )}
        {item.link && (
          <a
            href={item.link.href}
            className="mt-4 inline-flex items-center gap-1 text-sm font-semibold text-primary underline-offset-4 hover:underline"
          >
            {item.link.label}
            <ArrowLeft aria-hidden="true" className="h-4 w-4" />
          </a>
        )}
      </div>
    </li>
  );
}

/** The situations as rows. `journey` numbers them and adds a stepper on top
 *  that links to each one, for situations that follow each other in time. */
export function SituationList({
  situations,
  journey = false,
}: {
  situations: readonly Situation[];
  journey?: boolean;
}) {
  return (
    <>
      {journey && (
        <ol className="mx-auto mt-8 flex max-w-4xl flex-wrap items-center justify-center gap-x-1 gap-y-2">
          {situations.map((s, i) => (
            <li key={s.tag} className="flex items-center gap-1">
              <a
                href={s.id ? `#${s.id}` : undefined}
                className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1.5 text-sm font-semibold text-foreground/80 transition-colors hover:border-primary/50 hover:text-primary"
              >
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-primary/10 text-xs tabular-nums text-primary">
                  {i + 1}
                </span>
                {s.tag}
              </a>
              {i < situations.length - 1 && (
                <ArrowLeft aria-hidden="true" className="h-3.5 w-3.5 text-muted-foreground/60" />
              )}
            </li>
          ))}
        </ol>
      )}
      <ul className="mx-auto mt-10 flex max-w-5xl flex-col gap-6">
        {situations.map((s, i) => (
          <SituationRow key={s.situation} item={s} step={journey ? i + 1 : undefined} />
        ))}
      </ul>
    </>
  );
}

export function SituationsSection({
  id,
  eyebrow,
  title,
  intro,
  situations,
  journey = false,
  muted = false,
  children,
}: {
  id: string;
  eyebrow?: string;
  title: string;
  intro?: string;
  situations: readonly Situation[];
  journey?: boolean;
  /** Shaded band, to alternate with the sections around it. */
  muted?: boolean;
  /** More blocks under the list (e.g. a `SituationSubBlock`). */
  children?: ReactNode;
}) {
  return (
    <section id={id} className={cn("scroll-mt-20", muted && "border-y border-border bg-muted/20")}>
      <div className="mx-auto max-w-6xl px-4 py-16 sm:py-20">
        <SectionHeading eyebrow={eyebrow} title={title}>
          {intro && <p>{intro}</p>}
        </SectionHeading>
        <SituationList situations={situations} journey={journey} />
        {children}
      </div>
    </section>
  );
}

/** A titled group of situations inside a section, with its own anchor. */
export function SituationSubBlock({
  id,
  title,
  intro,
  situations,
}: {
  id: string;
  title: string;
  intro?: string;
  situations: readonly Situation[];
}) {
  return (
    <div id={id} className="scroll-mt-20 pt-16 sm:pt-20">
      <div className="mx-auto max-w-2xl text-center">
        <h3 className="text-xl font-bold tracking-tight text-foreground sm:text-2xl">{title}</h3>
        {intro && <p className="mt-3 text-base leading-relaxed text-muted-foreground">{intro}</p>}
      </div>
      <SituationList situations={situations} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// One conversation, step by step — the reader's messages as written, Rayhan's
// replies in brief, quotes verbatim.
// ---------------------------------------------------------------------------

export interface StoryBeat {
  /** The reader's messages, word for word as they were written. */
  you: readonly string[];
  /** What Rayhan does at this step: «يأتيك بالأحكام في وقائع مثلها». */
  label: string;
  /** Rayhan's reply, in brief. */
  answer: string;
  /** The question Rayhan asked back, word for word. */
  asks?: string;
  quote?: SourceQuote;
  /** A ruling or page the reply leaned on. */
  link?: { label: string; href: string };
}

export interface StoryDocument {
  /** What the reader asked for, word for word. */
  you: string;
  /** The document's own title and section headings, as written. */
  title: string;
  sections: readonly string[];
  /** e.g. which plans carry الكاتب. */
  note: string;
}

export function StorySection({
  id,
  eyebrow,
  title,
  intro,
  beats,
  document,
  footnote,
  muted = false,
}: {
  id: string;
  eyebrow?: string;
  title: string;
  intro?: string;
  beats: readonly StoryBeat[];
  document?: StoryDocument;
  footnote?: string;
  muted?: boolean;
}) {
  return (
    <section id={id} className={cn("scroll-mt-20", muted && "border-y border-border bg-muted/20")}>
      <div className="mx-auto max-w-3xl px-4 py-16 sm:py-20">
        <SectionHeading eyebrow={eyebrow} title={title}>
          {intro && <p>{intro}</p>}
        </SectionHeading>

        <ol className="relative mt-12 flex flex-col gap-10 before:absolute before:inset-y-4 before:start-4 before:w-px before:bg-border">
          {beats.map((beat, i) => (
            <li key={beat.label} className="relative ps-12">
              <span className="absolute start-0 top-0 flex h-8 w-8 items-center justify-center rounded-full bg-primary text-sm font-bold tabular-nums text-primary-foreground ring-4 ring-background">
                {i + 1}
              </span>
              <YouBubbles messages={beat.you} />
              <div className="mt-3 rounded-2xl border border-primary/30 bg-card p-5 shadow-sm">
                <p className="flex items-center gap-1.5 text-xs font-bold text-primary">
                  <Sparkles aria-hidden="true" className="h-3.5 w-3.5" />
                  ريحان: {beat.label}
                </p>
                <p className="mt-2 text-sm leading-7 text-foreground/90">{beat.answer}</p>
                {beat.asks && (
                  <p className="mt-3 rounded-lg bg-primary/5 px-3 py-2 text-sm font-semibold leading-7 text-primary">
                    ويسألك: {beat.asks}
                  </p>
                )}
                {beat.quote && <QuoteFigure quote={beat.quote} />}
                {beat.link && (
                  <Link
                    href={beat.link.href}
                    className="mt-3 inline-flex items-center gap-1 text-xs font-semibold text-primary underline-offset-4 hover:underline"
                  >
                    {beat.link.label}
                    <ArrowUpLeft aria-hidden="true" className="h-3.5 w-3.5" />
                  </Link>
                )}
              </div>
            </li>
          ))}

          {document && (
            <li className="relative ps-12">
              <span className="absolute start-0 top-0 flex h-8 w-8 items-center justify-center rounded-full bg-primary text-primary-foreground ring-4 ring-background">
                <FileText aria-hidden="true" className="h-4 w-4" />
              </span>
              <YouBubbles messages={[document.you]} />
              <div className="mt-3 overflow-hidden rounded-2xl border border-border bg-card shadow-md">
                <p className="flex items-center gap-1.5 border-b border-border bg-muted/40 px-5 py-2.5 text-xs font-semibold text-muted-foreground">
                  <FileText aria-hidden="true" className="h-3.5 w-3.5" />
                  مستند في مساحة العمل
                </p>
                <div className="px-5 py-5">
                  <h3 className="text-base font-bold leading-7 text-foreground">{document.title}</h3>
                  <ol className="mt-3 flex flex-col gap-1.5">
                    {document.sections.map((s, i) => (
                      <li key={s} className="flex gap-2 text-sm leading-6 text-muted-foreground">
                        <span className="w-5 shrink-0 tabular-nums text-foreground/60">{i + 1}.</span>
                        {s}
                      </li>
                    ))}
                  </ol>
                </div>
                <p className="border-t border-border bg-primary/5 px-5 py-2.5 text-xs font-medium leading-6 text-primary">
                  {document.note}
                </p>
              </div>
            </li>
          )}
        </ol>

        {footnote && (
          <p className="mt-10 text-center text-xs leading-6 text-muted-foreground">{footnote}</p>
        )}
      </div>
    </section>
  );
}

function YouBubbles({ messages }: { messages: readonly string[] }) {
  return (
    <div className="flex flex-col items-start gap-2">
      {messages.map((m, i) => (
        <div
          key={m}
          className="max-w-[90%] rounded-2xl rounded-ss-md bg-muted px-4 py-2.5 ring-1 ring-border"
        >
          {i === 0 && <p className="text-xs font-semibold text-muted-foreground">أنت</p>}
          <p className="text-base leading-7 text-foreground">{m}</p>
        </div>
      ))}
    </div>
  );
}
