"use client";

import { useEffect, useRef, useState } from "react";
import { Bell } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  ANNOUNCEMENT_PROSE_CLASS,
  AnnouncementNewPill,
  AnnouncementNote,
  AnnouncementPrice,
  AnnouncementProse,
  AnnouncementTile,
  formatAnnouncementDate,
} from "@/components/announcements/AnnouncementBody";
import { AnnouncementIcon } from "@/components/announcements/AnnouncementArt";
import {
  announcementArt,
  splitAnnouncementBody,
} from "@/components/announcements/announcement-parts";
import {
  useAnnouncements,
  useMarkAnnouncementsRead,
} from "@/hooks/use-announcements";
import { cn } from "@/lib/utils";
import type { Announcement } from "@/lib/contracts";

function MessagesSkeleton() {
  return (
    <div className="space-y-3">
      {Array.from({ length: 3 }).map((_, i) => (
        <div key={i} className="h-32 rounded-xl bg-muted/40 animate-pulse" />
      ))}
    </div>
  );
}

/**
 * /messages — every «رسائل ريحان» item the user can see, newest first. Unread
 * ones are marked read once the list is on screen; their highlight is kept for
 * this visit (snapshotted before the optimistic flip) so the reader can still
 * tell what is new.
 */
export function MessagesPage() {
  const { data, isLoading, isError, refetch, isFetching } = useAnnouncements();
  const markRead = useMarkAnnouncementsRead();
  const [freshIds, setFreshIds] = useState<ReadonlySet<string> | null>(null);
  // Snapshot ONCE. Guarded by a ref, not by `freshIds`: the optimistic flip
  // re-renders this page at a higher priority, from the committed state where
  // `freshIds` may still be null — the effect would then run again on the
  // already-flipped list and overwrite the snapshot with "nothing is new".
  const snapshotTaken = useRef(false);

  useEffect(() => {
    if (!data || snapshotTaken.current) return;
    snapshotTaken.current = true;
    const unread = data.items.filter((i) => !i.read).map((i) => i.announcement_id);
    setFreshIds(new Set(unread));
    if (unread.length > 0) markRead.mutate(unread);
  }, [data, markRead]);

  return (
    <div className="flex h-full flex-col overflow-hidden" dir="rtl">
      <div className="mx-auto flex h-full w-full max-w-xl flex-col px-4 py-8 sm:px-6">
        <h1 className="text-2xl font-semibold text-foreground">رسائل ريحان</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          آخر ما طوّرناه في ريحان، وما يهمّك معرفته عن اشتراكك.
        </p>

        <div className="mt-6 flex-1 overflow-y-auto pb-6">
          {isLoading ? (
            <MessagesSkeleton />
          ) : isError ? (
            <div className="rounded-xl border border-border bg-card p-6 text-center">
              <p className="text-sm text-muted-foreground">
                تعذّر تحميل الرسائل، حاول مجدداً.
              </p>
              <Button
                variant="outline"
                size="sm"
                className="mt-4"
                onClick={() => void refetch()}
                disabled={isFetching}
              >
                إعادة المحاولة
              </Button>
            </div>
          ) : !data || data.items.length === 0 ? (
            <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed border-border p-10 text-center">
              <Bell className="h-6 w-6 text-muted-foreground" aria-hidden />
              <p className="text-sm text-muted-foreground">لا توجد رسائل بعد</p>
            </div>
          ) : (
            <ul className="space-y-3">
              {data.items.map((item) => (
                <AnnouncementRow
                  key={item.announcement_id}
                  item={item}
                  fresh={freshIds?.has(item.announcement_id) ?? !item.read}
                />
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}

/**
 * One message on /messages — design ب «المسار»: the message's small icon (its
 * subject's glyph, or the generic bell), «جديد» + date, the title, the price
 * headline (only when the body has one), the prose, the actions as compact
 * tiles (side by side from `sm`) and the note. Only a fresh message gets the
 * green first tile; an older one stays quiet.
 */
function AnnouncementRow({ item, fresh }: { item: Announcement; fresh: boolean }) {
  const { lead, actions, note, price } = splitAnnouncementBody(item);
  const art = announcementArt(item);

  return (
    <li
      className={cn(
        "rounded-2xl border bg-card p-5",
        fresh ? "border-primary/40 shadow-sm" : "border-border",
      )}
      data-testid="announcement-item"
    >
      <div className="flex items-center gap-3.5">
        <span
          className={cn(
            "flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border",
            fresh ? "border-file-ref-border bg-surface-2" : "border-border bg-muted/50",
          )}
        >
          <AnnouncementIcon art={art} muted={!fresh} />
        </span>
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-2 text-xs text-muted-foreground">
            {fresh && <AnnouncementNewPill />}
            {formatAnnouncementDate(item.published_at)}
          </p>
          <h2 className="mt-0.5 text-base font-bold leading-7 text-foreground [text-wrap:balance]">
            {item.title}
          </h2>
        </div>
      </div>

      {price && <AnnouncementPrice price={price} size="row" className="mt-2.5" />}

      <AnnouncementProse markdown={lead} className={cn("mt-4", ANNOUNCEMENT_PROSE_CLASS)} />

      {actions.length > 0 && (
        <div className={cn("mt-4 grid gap-2.5", actions.length > 1 && "sm:grid-cols-2")}>
          {actions.map((action, i) => (
            <AnnouncementTile
              key={`${action.href}-${i}`}
              action={action}
              primary={fresh && i === 0}
              compact
            />
          ))}
        </div>
      )}

      {note && (
        <div className="mt-4">
          <AnnouncementNote markdown={note} />
        </div>
      )}
    </li>
  );
}
