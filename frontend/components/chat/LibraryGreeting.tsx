"use client";

import { BrandLockup } from "@/components/brand/BrandLockup";
import { useChatStore } from "@/stores/chat-store";
import { courtPhrase, greetingLead } from "@/lib/library/carry";
import { cn } from "@/lib/utils";
import type { LibraryGreeting as LibraryGreetingData } from "@/types";

interface LibraryGreetingProps {
  greeting: LibraryGreetingData;
  className?: string;
}

/**
 * The empty state of a conversation a library signup landed in
 * (`lib/library/carry.ts`): the new-chat hero (lockup + «مرحبا بك في ريحان»)
 * with Rayhan's question about the carried page in place of the tagline —
 *
 *   اش بتسأل عن هذا الحكم: <subject> من الدائرة التجارية بديوان المظالم
 *
 * Screen-only. The page itself rides the composer chip; this line is never sent
 * and never saved, so no agent sees it.
 *
 * The title falls back to the chip's, which the attach POST fills with the
 * page's real H1 — the path a reader who confirmed their email in a new tab
 * takes, since no page context was left for that tab.
 */
export function LibraryGreeting({ greeting, className }: LibraryGreetingProps) {
  const chipTitle = useChatStore(
    (s) =>
      s.pendingLibraryItems.find(
        (i) => i.pageType === greeting.pageType && i.pageId === greeting.pageId,
      )?.title ?? null,
  );
  const title = (greeting.title || chipTitle || "").trim();
  const court = greeting.pageType === "judgment" ? courtPhrase(greeting.source) : null;

  return (
    <div
      dir="rtl"
      lang="ar"
      className={cn(
        "flex-1 flex flex-col items-center justify-center px-4 py-8 text-center",
        className,
      )}
    >
      <BrandLockup className="h-20 mb-6" />
      <h1 className="text-2xl font-bold text-foreground mb-3">مرحبا بك في ريحان</h1>
      <p
        className="max-w-xl text-base sm:text-lg font-medium leading-loose text-foreground"
        data-testid="library-greeting"
      >
        {greetingLead(greeting.pageType)}
        {title ? (
          <>
            {": "}
            <span className="font-bold">{title}</span>
            {court ? ` من ${court}` : null}
          </>
        ) : null}
      </p>
    </div>
  );
}
