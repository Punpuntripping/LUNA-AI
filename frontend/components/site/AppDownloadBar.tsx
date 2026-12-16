"use client";

import { QrCode, X } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { DownloadQrTile } from "@/components/install/DownloadQrTile";
import { StoreBadges } from "@/components/install/StoreBadges";
import { track } from "@/lib/analytics/client";
import {
  APP_STORE_URL,
  GOOGLE_PLAY_URL,
  currentAppOS,
  hideAppBar,
  type AppStore,
} from "@/lib/app-stores";

/**
 * «تطبيق ريحان» — the slim bar ABOVE `SiteHeader` on every public page
 * (mounted by `SitePageShell`). In normal document flow, so it scrolls away
 * with the page while the sticky header keeps sticking under it.
 *
 * ⚠ NO STATE DECIDES WHAT IS SHOWN. The public pages are static/ISR, so this
 * markup is baked once and served to everyone: all three variants are always
 * rendered, and the pre-paint `<head>` script (`APP_BAR_HEAD_SCRIPT`,
 * `lib/app-stores.ts`) sets `data-app-os` / `data-app-bar` on `<html>`; the
 * CSS in `app/globals.css` (§ «App download bar») shows one variant or hides
 * the whole bar. Never move the OS choice into React state or an effect — it
 * would either mismatch on hydration or flash after paint.
 *
 * × and any store click hide it for 14 days on this device (`hideAppBar`).
 * The variants carry no Tailwind display utility: `.app-bar-variant` owns
 * `display`, and a utility on the same element would out-rank it.
 */
export function AppDownloadBar() {
  // The phone «تحميل» buttons. The desktop badges track inside StoreBadges.
  const handleStore = (store: AppStore) => {
    track("app_store_click", { store, surface: "top_bar" });
    hideAppBar();
  };

  const handleDismiss = () => {
    track("app_bar_dismissed", { platform: currentAppOS() });
    hideAppBar();
  };

  const focusRing =
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background";

  return (
    <div
      role="region"
      aria-label="تطبيق ريحان"
      data-testid="app-download-bar"
      className="app-download-bar border-b border-border/60 bg-surface-2"
    >
      <div className="mx-auto flex max-w-6xl items-center gap-2 px-4 py-1.5">
        {/* iPhone */}
        <div className="app-bar-variant min-w-0 flex-1 items-center gap-3" data-os="ios">
          <PhoneVariant
            subtitle="متاح الآن على App Store"
            href={APP_STORE_URL}
            focusRing={focusRing}
            testId="app-bar-ios"
            onClick={() => handleStore("app_store")}
          />
        </div>

        {/* Android */}
        <div className="app-bar-variant min-w-0 flex-1 items-center gap-3" data-os="android">
          <PhoneVariant
            subtitle="متاح الآن على Google Play"
            href={GOOGLE_PLAY_URL}
            focusRing={focusRing}
            testId="app-bar-android"
            onClick={() => handleStore("google_play")}
          />
        </div>

        {/* Desktop / other — also the no-JS default */}
        <div
          className="app-bar-variant min-w-0 flex-1 items-center justify-center gap-3"
          data-os="other"
          data-testid="app-bar-other"
        >
          <p className="hidden text-sm font-medium text-foreground md:block">
            تطبيق ريحان متاح الآن على آيفون وأندرويد
          </p>
          <StoreBadges
            surface="top_bar"
            onStoreClick={() => hideAppBar()}
          />
          <Popover>
            <PopoverTrigger asChild>
              <button
                type="button"
                aria-label="اعرض رمز QR لتحميل التطبيق"
                data-testid="app-bar-qr"
                className={`hidden h-10 shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-3 text-sm font-medium text-foreground transition-colors hover:bg-accent sm:inline-flex ${focusRing}`}
              >
                <QrCode className="h-4 w-4" aria-hidden="true" />
                رمز QR
              </button>
            </PopoverTrigger>
            <PopoverContent align="center" className="w-auto p-4">
              <DownloadQrTile size={144} />
            </PopoverContent>
          </Popover>
        </div>

        <button
          type="button"
          onClick={handleDismiss}
          aria-label="إغلاق شريط تطبيق ريحان"
          data-testid="app-bar-close"
          className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground ${focusRing}`}
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

interface PhoneVariantProps {
  subtitle: string;
  href: string;
  focusRing: string;
  testId: string;
  onClick: () => void;
}

/** One phone row: icon · «تطبيق ريحان» + store line · «تحميل». */
function PhoneVariant({ subtitle, href, focusRing, testId, onClick }: PhoneVariantProps) {
  return (
    <>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src="/icon-192.png"
        alt=""
        width={36}
        height={36}
        className="h-9 w-9 shrink-0 rounded-lg"
      />
      <div className="min-w-0 flex-1 leading-tight">
        <p className="truncate text-sm font-semibold text-foreground">تطبيق ريحان</p>
        <p className="truncate text-xs text-muted-foreground">{subtitle}</p>
      </div>
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        data-testid={testId}
        onClick={onClick}
        className={`inline-flex h-10 shrink-0 items-center justify-center rounded-full bg-primary px-5 text-sm font-semibold text-primary-foreground transition-colors hover:bg-primary-hover ${focusRing}`}
      >
        تحميل
      </a>
    </>
  );
}
