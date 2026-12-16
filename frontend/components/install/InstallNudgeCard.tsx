"use client";

import { useEffect } from "react";
import { Smartphone, X } from "lucide-react";
import { DownloadQrTile } from "@/components/install/DownloadQrTile";
import { StoreBadges } from "@/components/install/StoreBadges";
import { detectMobileOS, type AppStore, type MobileOS } from "@/lib/app-stores";
import { selectIsAnyStreaming, useChatStore } from "@/stores/chat-store";
import { useInstallNudgeStore } from "@/stores/install-nudge-store";

/** Which badges each OS gets. Desktop gets both and the QR below them. */
const STORES_FOR: Record<MobileOS, readonly AppStore[]> = {
  ios: ["app_store"],
  android: ["google_play"],
  other: ["app_store", "google_play"],
};

/**
 * «تطبيق ريحان متاح الآن» — the chat card offering the store apps. Trigger
 * design: `.claude/plans/install_app_nudge.md` §B (it began as the
 * add-to-home-screen nudge; since the store apps went live, 2026-12, its
 * content is the store offer and the «كيف؟» step flow is gone).
 *
 * Mounted unconditionally in `ChatLayoutClient` beside `<EduLessonHost />` and
 * renders `null` almost always; every gate lives in `install-nudge-store`.
 * OS split as everywhere else (`detectMobileOS`): iPhone → App Store badge,
 * Android → Google Play badge, anything else → both badges + the QR. The card
 * only renders after a client-side `isOpen`, so reading the UA here can never
 * mismatch a server render.
 *
 * Same slot and visual family as `EduLessonCard`: bottom-END (left in RTL, clear
 * of the sidebar), z-40 — under the sidebar, the mobile workspace overlay and
 * every portalled Radix layer. NOT a Dialog: it never traps focus or blocks the
 * composer. The two cards never stack — each engine stands down while the
 * other is up.
 */
export function InstallNudgeCard() {
  const isOpen = useInstallNudgeStore((s) => s.isOpen);
  // Any conversation streaming in this tab (parallel conversations).
  const isStreaming = useChatStore(selectIsAnyStreaming);

  // A second send can start before the user reads the card — step aside. The
  // impression is already counted; the card does not come back this session.
  useEffect(() => {
    if (isStreaming) useInstallNudgeStore.getState().hide();
  }, [isStreaming]);

  if (!isOpen || isStreaming) return null;

  const os = detectMobileOS(
    typeof navigator === "undefined" ? null : navigator.userAgent,
  );

  return (
    <div
      dir="rtl"
      lang="ar"
      role="status"
      aria-live="polite"
      data-testid="install-nudge-card"
      className="
        animate-fab-in fixed bottom-24 end-4 z-40
        w-[min(20rem,calc(100vw-2rem))]
        rounded-lg border border-border bg-card p-4 shadow-lg
      "
      style={{ marginBottom: "env(safe-area-inset-bottom)" }}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2">
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary">
            <Smartphone className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-foreground">
              تطبيق ريحان متاح الآن
            </h3>
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              حمّل التطبيق وادخل بحسابك نفسه
            </p>
          </div>
        </div>
        {/* 44px hit area around a small glyph (mobile-compat rule). */}
        <button
          type="button"
          onClick={() => useInstallNudgeStore.getState().dismiss()}
          aria-label="إغلاق"
          data-testid="install-nudge-close"
          className="-me-3 -mt-3 flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="mt-4 flex flex-col items-center gap-4">
        <StoreBadges
          surface="chat_card"
          stores={STORES_FOR[os]}
          className="justify-center"
          // A store click is the card's call to action: close it and snooze,
          // exactly as «كيف؟» did (keeps `install_nudge_how` meaningful).
          onStoreClick={() => useInstallNudgeStore.getState().how()}
        />
        {os === "other" && <DownloadQrTile size={112} />}
      </div>
    </div>
  );
}
