/**
 * «تطبيق ريحان» on the two stores — the single source of truth for the store
 * links, the app identifiers and the OS split that every surface uses (the
 * top bar on the public site, the chat card, `/about_us/app`, the `/download`
 * smart link and the `MobileApplication` JSON-LD).
 *
 * Both apps are only sold in the 6 GCC countries; the App Store link carries
 * the `sa` storefront, Apple redirects other GCC storefronts itself.
 *
 * ⚠ PURE MODULE — no `"use client"`, no DOM at import time. The `/download`
 * route handler, server components and the root layout all import it.
 */

/** Google Play package name. */
export const ANDROID_PACKAGE = "com.rayhanai.app";

/** App Store app id (numeric, without the `id` prefix). */
export const IOS_APP_ID = "6835106802";

/** Listing «ريحان - المساعد القانوني الذكي». */
export const APP_STORE_URL = `https://apps.apple.com/sa/app/id${IOS_APP_ID}`;

/** Listing «ريحان - المساعد القانوني». */
export const GOOGLE_PLAY_URL = `https://play.google.com/store/apps/details?id=${ANDROID_PACKAGE}`;

/** The public page with both badges — `/download`'s fallback for desktops. */
export const APP_PAGE_PATH = "/about_us/app";

/** The store a click went to — the `store` prop of `app_store_click`. */
export type AppStore = "app_store" | "google_play";

export const STORE_URLS: Record<AppStore, string> = {
  app_store: APP_STORE_URL,
  google_play: GOOGLE_PLAY_URL,
};

export type MobileOS = "ios" | "android" | "other";

/**
 * The two UA tests, kept as data so the inline `<head>` script below runs the
 * SAME expressions as `detectMobileOS` instead of a hand-copied pair that can
 * drift. iPadOS in its desktop-Safari mode reports a Mac UA and lands in
 * `other` — it still gets both badges, which link to the same App Store page.
 */
const IOS_UA = /iPhone|iPad|iPod/;
const ANDROID_UA = /Android/;

export function detectMobileOS(userAgent: string | null | undefined): MobileOS {
  if (!userAgent) return "other";
  if (IOS_UA.test(userAgent)) return "ios";
  if (ANDROID_UA.test(userAgent)) return "android";
  return "other";
}

// ---------------------------------------------------------------------------
// The top bar's pre-paint switch.
// ---------------------------------------------------------------------------

/** localStorage: epoch ms until which the top bar stays hidden. */
export const APP_BAR_HIDDEN_UNTIL_KEY = "rayhan.app_bar_hidden_until";

/** × or a store click hides the top bar on this device for two weeks. */
export const APP_BAR_HIDE_MS = 14 * 24 * 60 * 60 * 1000;

/**
 * Runs from `<head>` in the root layout, before the body is parsed — the
 * next-themes pattern. The public pages are static/ISR, so the server HTML of
 * the bar is the SAME for every visitor: all three variants are in it, and this
 * script only sets two attributes on `<html>` that plain CSS reads
 * (`app/globals.css` § «App download bar»):
 *
 *   data-app-os="ios|android|other"  → which variant is visible
 *   data-app-bar="off"               → hidden (dismissed within 14 days)
 *
 * No React state decides any of it, so there is nothing to mismatch on
 * hydration (`<html>` already carries `suppressHydrationWarning` for
 * next-themes) and nothing moves after first paint.
 *
 * CSP: allowed by the `'unsafe-inline'` in `script-src` (`next.config.mjs`) —
 * the same allowance Next's own inline flight scripts and next-themes' script
 * already rely on. Everything is wrapped in try/catch: storage can throw in
 * private modes, and a failure must leave the page exactly as served.
 */
export const APP_BAR_HEAD_SCRIPT = `(function(){try{var d=document.documentElement,u=navigator.userAgent||"";d.setAttribute("data-app-os",${IOS_UA}.test(u)?"ios":${ANDROID_UA}.test(u)?"android":"other");var t=Number(localStorage.getItem(${JSON.stringify(APP_BAR_HIDDEN_UNTIL_KEY)}));if(t&&t>Date.now())d.setAttribute("data-app-bar","off")}catch(e){}})();`;

/**
 * Hide the top bar now (every mounted copy, via the `<html>` attribute) and
 * for the next 14 days on this device. Client-only; a no-op on the server.
 */
export function hideAppBar(): void {
  if (typeof window === "undefined") return;
  try {
    document.documentElement.setAttribute("data-app-bar", "off");
    window.localStorage.setItem(
      APP_BAR_HIDDEN_UNTIL_KEY,
      String(Date.now() + APP_BAR_HIDE_MS),
    );
  } catch {
    // Storage blocked — the bar is still hidden for this page view.
  }
}

/** The OS the head script settled on — client-only, `other` on the server. */
export function currentAppOS(): MobileOS {
  if (typeof document === "undefined") return "other";
  const value = document.documentElement.getAttribute("data-app-os");
  return value === "ios" || value === "android" ? value : "other";
}
