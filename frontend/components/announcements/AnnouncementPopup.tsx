"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  ANNOUNCEMENT_PROSE_CLASS,
  AnnouncementNewPill,
  AnnouncementNote,
  AnnouncementPrice,
  AnnouncementProse,
  AnnouncementTile,
  formatAnnouncementDate,
} from "@/components/announcements/AnnouncementBody";
import { AnnouncementDrawing, AnnouncementIcon } from "@/components/announcements/AnnouncementArt";
import {
  announcementArt,
  splitAnnouncementBody,
} from "@/components/announcements/announcement-parts";
import {
  useAnnouncements,
  useMarkAnnouncementsRead,
} from "@/hooks/use-announcements";
import { cn } from "@/lib/utils";
import { unreadOldestFirst, type Announcement } from "@/lib/contracts";

/** How often a waiting message re-checks whether the screen is free. The first
 *  check is one interval in, so the self-gating first-run dialogs mounted
 *  beside this one (رمز التفعيل, المهنة, عرض الشهر الأول) claim the screen first. */
const RETRY_MS = 1500;

/** `p-0 sm:p-0` also drops the phone sheet's bottom padding — the body adds the
 *  safe-area inset itself. Focus lands on the dialog (see `onOpenAutoFocus`). */
const POPUP_CLASS = "max-w-[32rem] gap-0 p-0 sm:p-0 sm:rounded-2xl focus-visible:outline-none";

/** Any open Radix dialog/sheet — incl. the phone sidebar drawer and the mobile
 *  workspace overlay. A message never lands on top of something the user opened. */
function aDialogIsOpen(): boolean {
  return document.querySelector('[role="dialog"]') !== null;
}

/**
 * «رسائل ريحان» popup — every unread message pops up once, oldest first, one at
 * a time (.claude/plans/announcements.md D2). Closing it any way (X, a tap
 * outside, Esc), or pressing one of its links, marks it read; the next unread
 * one follows. Not on /messages itself, which lists them all. Anything that
 * slips by stays counted on the sidebar bell.
 */
export function AnnouncementPopup() {
  const pathname = usePathname();
  const { data } = useAnnouncements();
  const markRead = useMarkAnnouncementsRead();
  const [current, setCurrent] = useState<Announcement | null>(null);
  const contentRef = useRef<HTMLDivElement>(null);

  const onMessagesPage = pathname?.startsWith("/messages") ?? false;
  const next = useMemo(
    () => (data ? (unreadOldestFirst(data.items)[0] ?? null) : null),
    [data],
  );

  useEffect(() => {
    if (current || !next || onMessagesPage) return;
    const timer = window.setInterval(() => {
      if (aDialogIsOpen()) return;
      window.clearInterval(timer);
      setCurrent(next);
    }, RETRY_MS);
    return () => window.clearInterval(timer);
  }, [current, next, onMessagesPage]);

  if (!current) return null;

  const close = () => {
    markRead.mutate([current.announcement_id]);
    setCurrent(null);
  };

  return (
    <Dialog open onOpenChange={(open) => !open && close()}>
      <DialogContent
        ref={contentRef}
        className={POPUP_CLASS}
        presentation="mobileSheet"
        dir="rtl"
        lang="ar"
        data-testid="announcement-popup"
        // Focus the dialog itself, not its first button: Radix skips links and
        // would land on the X, which then wears a focus ring on a popup nobody
        // has touched yet. Tab still reaches every control.
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          contentRef.current?.focus();
        }}
      >
        {/* No inner scroll box: DialogContent already scrolls as a whole, and a
            nested one drew a scrollbar on sub-pixel overflow even for short text. */}
        <AnnouncementPopupBody item={current} onNavigate={close} />
      </DialogContent>
    </Dialog>
  );
}

/**
 * Design ب «المسار»: a dotted plate on top — the message's drawing when it has
 * one (`announcementArt`), otherwise the generic icon — then «جديد» + date, the
 * title, the price headline (only when the body has one), the prose, the
 * actions as tiles, and the note centred under them.
 */
function AnnouncementPopupBody({
  item,
  onNavigate,
}: {
  item: Announcement;
  onNavigate: () => void;
}) {
  const { lead, actions, note, price } = splitAnnouncementBody(item);
  const art = announcementArt(item);
  const sideBySide = actions.length > 1;

  return (
    <>
      <div
        className={cn(
          "relative overflow-hidden border-b border-border bg-surface-2/70 px-6",
          art ? "pb-4 pt-7" : "flex justify-center pb-5 pt-7",
        )}
      >
        <div
          aria-hidden
          className="absolute inset-0 bg-[radial-gradient(var(--border-strong)_1px,transparent_1px)] opacity-70 [background-size:16px_16px] [mask-image:radial-gradient(ellipse_at_center,black_35%,transparent_80%)]"
        />
        {art ? (
          <AnnouncementDrawing art={art} className="relative mx-auto h-auto w-full max-w-[400px]" />
        ) : (
          <span className="relative flex h-14 w-14 items-center justify-center rounded-2xl border border-border bg-card shadow-sm">
            <AnnouncementIcon art={art} muted={false} className="h-6 w-6" />
          </span>
        )}
      </div>

      <div className="px-6 pb-[calc(1.5rem+env(safe-area-inset-bottom))] pt-5 sm:pb-6">
        <div className="flex items-center gap-2">
          <AnnouncementNewPill />
          <DialogDescription className="text-xs text-muted-foreground">
            {formatAnnouncementDate(item.published_at)}
          </DialogDescription>
        </div>
        {/* With a price headline the price leads, so the title steps down. */}
        <DialogTitle
          className={cn(
            "mt-2.5 font-bold leading-[1.55] tracking-normal text-foreground [text-wrap:balance]",
            price ? "text-[17px]" : "text-[22px]",
          )}
        >
          {item.title}
        </DialogTitle>

        {price && <AnnouncementPrice price={price} size="popup" className="mt-2.5" />}

        <AnnouncementProse
          markdown={lead}
          onNavigate={onNavigate}
          className={cn("mt-3", ANNOUNCEMENT_PROSE_CLASS)}
        />

        {actions.length > 0 && (
          <div className={cn("mt-5 grid gap-3", sideBySide && "sm:grid-cols-2")}>
            {actions.map((action, i) => (
              <AnnouncementTile
                key={`${action.href}-${i}`}
                action={action}
                primary={i === 0}
                stacked={sideBySide}
                onNavigate={onNavigate}
              />
            ))}
          </div>
        )}

        {note && (
          <div className="mt-5">
            <AnnouncementNote markdown={note} centered onNavigate={onNavigate} />
          </div>
        )}
      </div>
    </>
  );
}
