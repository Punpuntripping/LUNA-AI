"use client";

import { track } from "@/lib/analytics/client";
import { cn } from "@/lib/utils";
import { STORE_URLS, type AppStore } from "@/lib/app-stores";

/** Where the badges sat — the `surface` prop of `app_store_click`.
 *  `campaign_page` = the closing block of an ad landing page
 *  (`/learn/commercial-disputes`, `/learn/contracting-real-estate`,
 *  `/learn/execution-law`, `/learn/lawyer-cases`,
 *  `/vs-chatgpt`), via `StoreAppsCard`; `landing` = the same card under the
 *  closing call of `/` and `/about_us`. */
export type StoreSurface = "top_bar" | "chat_card" | "app_page" | "campaign_page" | "landing";

/**
 * The official store badges, used UNMODIFIED (no recolour, crop or re-typeset —
 * both stores' brand rules). Shared by the top bar, the chat card and
 * `/about_us/app`, so the sizing rule below has one home.
 *
 * Sizing. `height` is the VISIBLE badge height, the same for both:
 *   - Apple's SVG is the badge edge to edge (119.66 × 40 viewBox). Black on
 *     light, white on dark (two `<img>`s, the theme class picks one).
 *   - Google's PNG (646 × 250) carries Google's required transparent clear
 *     space: the art itself is the 564 × 168 box at (41, 41). Matching the
 *     visible heights therefore renders the PNG at `height × 250 / 168`, and a
 *     negative block margin of the padding takes the extra height back out of
 *     the row, so a row of badges is exactly `height` tall. The side padding
 *     stays and doubles as the clear space between the two badges.
 *
 * Plain `<img>`, not `next/image`: SVGs would need `unoptimized` anyway, and
 * these are tiny static files served straight from `public/brand/stores/`.
 */

const APPLE_VIEWBOX_W = 119.66407;
const APPLE_VIEWBOX_H = 40;
const PLAY_PNG_W = 646;
const PLAY_PNG_H = 250;
/** Height of the visible Google badge art inside the PNG. */
const PLAY_ART_H = 168;
/** Transparent padding above (and below) the art inside the PNG. */
const PLAY_PAD = 41;

const SIZES = { md: 40, lg: 52 } as const;

interface StoreBadgesProps {
  surface: StoreSurface;
  /** Which badges, in order. Default: both. */
  stores?: readonly AppStore[];
  size?: keyof typeof SIZES;
  className?: string;
  /** Called after the click is tracked (e.g. the top bar hides itself). */
  onStoreClick?: (store: AppStore) => void;
}

const BOTH: readonly AppStore[] = ["app_store", "google_play"];

export function StoreBadges({
  surface,
  stores = BOTH,
  size = "md",
  className,
  onStoreClick,
}: StoreBadgesProps) {
  const height = SIZES[size];
  const appleWidth = Math.round((height * APPLE_VIEWBOX_W) / APPLE_VIEWBOX_H);
  const playHeight = Math.round((height * PLAY_PNG_H) / PLAY_ART_H);
  const playWidth = Math.round((playHeight * PLAY_PNG_W) / PLAY_PNG_H);
  const playPad = Math.round((height * PLAY_PAD) / PLAY_ART_H);

  const handleClick = (store: AppStore) => {
    track("app_store_click", { store, surface });
    onStoreClick?.(store);
  };

  const linkClass =
    "inline-flex shrink-0 items-center rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background";

  return (
    <div className={cn("flex flex-wrap items-center gap-2", className)}>
      {stores.map((store) =>
        store === "app_store" ? (
          <a
            key={store}
            href={STORE_URLS.app_store}
            target="_blank"
            rel="noopener noreferrer"
            className={linkClass}
            data-testid={`store-badge-app-store-${surface}`}
            onClick={() => handleClick("app_store")}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/brand/stores/app-store-ar-black.svg"
              alt="تنزيل من App Store"
              width={appleWidth}
              height={height}
              style={{ height, width: appleWidth }}
              className="block dark:hidden"
            />
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/brand/stores/app-store-ar-white.svg"
              alt="تنزيل من App Store"
              width={appleWidth}
              height={height}
              style={{ height, width: appleWidth }}
              className="hidden dark:block"
            />
          </a>
        ) : (
          <a
            key={store}
            href={STORE_URLS.google_play}
            target="_blank"
            rel="noopener noreferrer"
            className={linkClass}
            style={{ marginBlock: -playPad }}
            data-testid={`store-badge-google-play-${surface}`}
            onClick={() => handleClick("google_play")}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/brand/stores/google-play-ar.png"
              alt="احصل عليه من Google Play"
              width={playWidth}
              height={playHeight}
              style={{ height: playHeight, width: playWidth }}
              className="block"
            />
          </a>
        ),
      )}
    </div>
  );
}
