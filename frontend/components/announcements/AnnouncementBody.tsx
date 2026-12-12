"use client";

import type { MouseEvent, ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  BookOpen,
  Compass,
  ExternalLink,
  FolderOpen,
  Gem,
  MessagesSquare,
  type LucideIcon,
} from "lucide-react";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { RiyalSymbol } from "@/components/icons/RiyalSymbol";
import {
  isInAppPath,
  type AnnouncementAction,
  type AnnouncementPriceHeadline,
} from "@/components/announcements/announcement-parts";
import { AR_DATE_LOCALE } from "@/lib/format/numerals";
import { cn } from "@/lib/utils";

// Pieces shared by the «رسائل ريحان» popup (AnnouncementPopup) and the /messages
// rows (MessagesPage). How a message is cut into lead / actions / note, and
// which drawing it gets: announcement-parts.ts.

const DATE_FORMAT = new Intl.DateTimeFormat(AR_DATE_LOCALE, {
  calendar: "gregory",
  year: "numeric",
  month: "long",
  day: "numeric",
});

export function formatAnnouncementDate(iso: string): string {
  const at = Date.parse(iso);
  return Number.isNaN(at) ? "" : DATE_FORMAT.format(new Date(at));
}

/** Body text of a message (popup and row alike). */
export const ANNOUNCEMENT_PROSE_CLASS =
  "text-text-secondary [&_p]:mb-3 [&_p]:text-[15px] [&_p]:leading-7";

/** Sizes of the price headline: the popup (phone sheet → `sm` dialog) and the
 *  smaller /messages row. */
const PRICE_SIZES = {
  popup: {
    now: "text-[40px] sm:text-[46px]",
    riyal: "h-[30px] sm:h-[34px]",
    was: "text-[22px]",
  },
  row: {
    now: "text-[34px]",
    riyal: "h-[26px]",
    was: "text-[18px]",
  },
} as const;

/**
 * The price headline under a message's title (a body line
 * `**690.90** ~~990.90~~`, see `splitAnnouncementBody`): the price large with
 * the riyal symbol in green, the list price beside it, muted and struck. Both
 * strings are shown exactly as the message writes them (Latin digits).
 */
export function AnnouncementPrice({
  price,
  size,
  className,
}: {
  price: AnnouncementPriceHeadline;
  size: keyof typeof PRICE_SIZES;
  className?: string;
}) {
  const s = PRICE_SIZES[size];
  return (
    <div
      className={cn("flex flex-wrap items-baseline gap-x-3.5 gap-y-1.5", className)}
      data-testid="announcement-price"
    >
      <span
        className={`inline-flex items-center gap-2 font-bold leading-[1.15] tracking-[-0.5px] tabular-nums text-foreground ${s.now}`}
      >
        {price.now}
        <RiyalSymbol className={`w-auto shrink-0 text-primary ${s.riyal}`} />
      </span>
      <span
        className={`font-medium tabular-nums text-muted-foreground line-through decoration-2 ${s.was}`}
      >
        <span className="sr-only">بدلاً من </span>
        {price.was}
      </span>
    </div>
  );
}

/** «جديد» — the popup always (it only shows unread messages), a row while fresh. */
export function AnnouncementNewPill() {
  return (
    <span className="inline-flex items-center rounded-full bg-primary/10 px-2.5 py-px text-[11px] font-bold leading-5 text-primary ring-1 ring-inset ring-primary/25">
      جديد
    </span>
  );
}

/** An action's icon, from where it goes — no per-message setting. */
function actionIcon(href: string): LucideIcon {
  if (/^\/chats?(\/|$)/.test(href)) return MessagesSquare;
  if (/^\/learn(\/|$)/.test(href)) return BookOpen;
  if (/^\/(pricing|pay)(\/|$)/.test(href)) return Gem;
  if (/^\/files(\/|$)/.test(href)) return FolderOpen;
  if (href.startsWith("https://")) return ExternalLink;
  return Compass;
}

/**
 * One action's anchor. An in-app path navigates in this tab (Next `Link`) and
 * calls `onNavigate` (the popup closes = marked read); anything else opens a
 * new tab, as the link button always did.
 */
function AnnouncementActionLink({
  action,
  onNavigate,
  className,
  children,
}: {
  action: AnnouncementAction;
  onNavigate?: () => void;
  className?: string;
  children: ReactNode;
}) {
  if (isInAppPath(action.href)) {
    return (
      <Link href={action.href} className={className} onClick={onNavigate}>
        {children}
      </Link>
    );
  }
  return (
    <a
      href={action.href}
      target="_blank"
      rel="noopener noreferrer"
      className={className}
      onClick={onNavigate}
    >
      {children}
    </a>
  );
}

/**
 * One action as a tile: the first action solid green, the others the mauve of
 * «من مستنداتك».
 *   `stacked` — popup with two or more actions: a row (icon · label · arrow) on
 *               a phone, a tile (icon + arrow on top, label under) from `sm`,
 *               two side by side.
 *   `compact` — the smaller row used on /messages.
 *   neither   — a full-width row (a popup with a single action).
 */
export function AnnouncementTile({
  action,
  primary,
  stacked = false,
  compact = false,
  onNavigate,
}: {
  action: AnnouncementAction;
  primary: boolean;
  stacked?: boolean;
  compact?: boolean;
  onNavigate?: () => void;
}) {
  const Icon = actionIcon(action.href);
  const arrow = cn(
    "h-4 w-4 shrink-0 transition-transform group-hover:-translate-x-1",
    primary ? "opacity-90" : "opacity-70",
  );
  return (
    <AnnouncementActionLink
      action={action}
      onNavigate={onNavigate}
      className={cn(
        "group flex items-center gap-3 rounded-xl ring-offset-background transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
        compact ? "p-3" : "p-3.5",
        stacked && "sm:flex-col sm:items-stretch sm:gap-4 sm:p-4",
        primary
          ? "bg-primary text-primary-foreground shadow-md hover:bg-primary-hover"
          : "border border-file-ref-border bg-file-ref text-file-ref-fg shadow-file-ref hover:bg-file-ref-hover",
      )}
    >
      <span className={cn("flex items-center", stacked && "sm:justify-between")}>
        <span
          className={cn(
            "flex shrink-0 items-center justify-center rounded-lg",
            compact ? "h-8 w-8" : "h-9 w-9",
            primary ? "bg-primary-foreground/15" : "bg-card/80",
          )}
        >
          <Icon className="h-[18px] w-[18px]" aria-hidden />
        </span>
        {stacked && <ArrowLeft className={cn(arrow, "hidden sm:block")} aria-hidden />}
      </span>
      <span
        className={cn(
          "min-w-0 flex-1 font-semibold",
          compact ? "text-sm leading-6" : "text-[15px] leading-6",
          stacked && "sm:leading-7",
        )}
      >
        {action.label}
      </span>
      <ArrowLeft className={cn(arrow, stacked && "sm:hidden")} aria-hidden />
    </AnnouncementActionLink>
  );
}

/**
 * Markdown prose of a message. A single newline is a visible line break
 * (`pre-line` on <p> only — on the container it would also render the "\n"
 * text nodes react-markdown leaves between blocks).
 *
 * `MarkdownRenderer` opens every link in a new tab (right for chat, and left
 * untouched). Here an in-app link inside the prose is caught on its way up and
 * routed in this tab instead, calling `onNavigate` — a modified click (new
 * tab/window) is left to the browser.
 */
export function AnnouncementProse({
  markdown,
  onNavigate,
  className,
}: {
  markdown: string;
  onNavigate?: () => void;
  className?: string;
}) {
  const router = useRouter();
  if (!markdown) return null;

  const onClickCapture = (event: MouseEvent<HTMLDivElement>) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    const anchor = event.target instanceof Element ? event.target.closest("a") : null;
    const href = anchor?.getAttribute("href") ?? "";
    if (!isInAppPath(href)) return;
    event.preventDefault();
    onNavigate?.();
    router.push(href);
  };

  return (
    <div onClickCapture={onClickCapture}>
      <MarkdownRenderer
        content={markdown}
        className={cn("[&_p]:whitespace-pre-line [&_p]:[text-wrap:pretty]", className)}
      />
    </div>
  );
}

/** The quiet line after the actions (e.g. which plans have the feature). */
export function AnnouncementNote({
  markdown,
  centered = false,
  onNavigate,
}: {
  markdown: string;
  centered?: boolean;
  onNavigate?: () => void;
}) {
  if (!markdown) return null;
  return (
    <div className={cn("flex items-start gap-1.5", centered && "justify-center text-center")}>
      <Gem className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden />
      <AnnouncementProse
        markdown={markdown}
        onNavigate={onNavigate}
        className="text-muted-foreground [&_p]:mb-0 [&_p]:text-xs [&_p]:leading-5"
      />
    </div>
  );
}
