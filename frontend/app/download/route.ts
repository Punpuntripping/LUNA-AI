import {
  APP_PAGE_PATH,
  APP_STORE_URL,
  GOOGLE_PLAY_URL,
  detectMobileOS,
} from "@/lib/app-stores";

/**
 * `rayhanai.com/download` — the smart link behind the QR code and anything we
 * print or share: an iPhone goes to the App Store, an Android phone to Google
 * Play, everything else to `/about_us/app` (both badges + the QR).
 *
 * ⚠ NEVER CACHEABLE. The answer depends on the User-Agent, and Cloudflare sits
 * in front: a cached 302 would send every later visitor to whichever store the
 * first one was sent to. `private, no-store` keeps it out of every shared
 * cache, and `Vary: User-Agent` says why for any cache that looks anyway.
 *
 * ⚠ The fallback Location is RELATIVE on purpose. `request.url` in the
 * standalone server is `localhost:PORT` (see middleware.ts), so an absolute URL
 * built from it would redirect desktops to localhost.
 *
 * Not in the sitemap: it is a redirect, never a page.
 */
export const dynamic = "force-dynamic";

const NO_CACHE_HEADERS = {
  "Cache-Control": "private, no-store",
  Vary: "User-Agent",
} as const;

function redirectFor(userAgent: string | null): Response {
  const os = detectMobileOS(userAgent);
  const location =
    os === "ios" ? APP_STORE_URL : os === "android" ? GOOGLE_PLAY_URL : APP_PAGE_PATH;
  return new Response(null, {
    status: 302,
    headers: { Location: location, ...NO_CACHE_HEADERS },
  });
}

export function GET(request: Request): Response {
  return redirectFor(request.headers.get("user-agent"));
}

export function HEAD(request: Request): Response {
  return redirectFor(request.headers.get("user-agent"));
}
