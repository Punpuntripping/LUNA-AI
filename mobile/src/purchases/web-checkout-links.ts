import { WEB_URL } from "@/config/env";

// P6 (plan 07 §4, plan 08 §4.2): the web checkout never opens from the app —
// store rules (App Review 3.1.1 / Play payments policy, mobile/CLAUDE.md rule 8).
// A link to it in an answer or a «رسائل ريحان» message opens the paywall when
// the in-app purchase entry points are visible, and does nothing otherwise.
// Pure (no native imports): unit-tested under node. The terms pages
// (`/promo-terms`, `/terms`, `/privacy`) are not checkout and stay allowed.

/** Scheme + authority + path of an http(s) URL. Query and hash are ignored. */
const HTTP_URL = /^https?:\/\/([^/?#]*)([^?#]*)/i;

/** `/pricing`, `/pay`, and anything under them (`/pay/pro`, `/pay/callback`). */
const CHECKOUT_PATH = /^\/(?:pricing|pay)(?:\/|$)/i;

/** Host of an authority: no user info, no port, no trailing dot, lower case. */
function hostOf(authority: string): string {
  const host = authority.slice(authority.lastIndexOf("@") + 1).replace(/:\d*$/, "");
  return host.replace(/\.$/, "").toLowerCase();
}

/** What a browser would request: percent-decoded, `//` collapsed, `.` / `..`
 *  segments resolved — so `/x/../pricing` or `/%70ay` cannot slip through. */
function normalizePath(raw: string): string {
  let path = raw;
  try {
    path = decodeURIComponent(raw);
  } catch {
    // Malformed escape: keep the raw text.
  }
  const out: string[] = [];
  for (const segment of path.split("/")) {
    if (segment === "" || segment === ".") continue;
    if (segment === "..") out.pop();
    else out.push(segment);
  }
  const trailing = path.endsWith("/") && out.length > 0 ? "/" : "";
  return `/${out.join("/")}${trailing}`;
}

function parse(url: string): { host: string; path: string } | null {
  // A browser drops tabs / newlines anywhere in a URL and reads `\` as `/`.
  const cleaned = url.trim().replace(/[\t\n\r]/g, "").replace(/\\/g, "/");
  const m = HTTP_URL.exec(cleaned);
  return m ? { host: hostOf(m[1]), path: normalizePath(m[2]) } : null;
}

const CHECKOUT_HOSTS: ReadonlySet<string> = new Set(
  [
    parse(WEB_URL)?.host,
    "rayhanai.com",
    "www.rayhanai.com",
    // the Railway origin of the same site (security review 2026-10-28 H1)
    "luna-frontend-production-1124.up.railway.app",
  ].filter((h): h is string => !!h),
);

/** The payment provider behind web checkout: any page on it is checkout. */
function isMoyasarHost(host: string): boolean {
  return host === "moyasar.com" || host.endsWith(".moyasar.com");
}

/** True for the web's pricing / checkout pages on the site's own hosts
 *  (`https://rayhanai.com/pricing`, `…/pay/pro?x=1`) and for any Moyasar page. */
export function isWebCheckoutUrl(url: string): boolean {
  const parsed = parse(url);
  if (parsed === null) return false;
  if (isMoyasarHost(parsed.host)) return true;
  return CHECKOUT_HOSTS.has(parsed.host) && CHECKOUT_PATH.test(parsed.path);
}
