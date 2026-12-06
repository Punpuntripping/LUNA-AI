/**
 * Library → conversation landing (owner decision 2026-12-06).
 *
 * A visitor who signs up (or signs in) from a library DOCUMENT page no longer
 * goes back to that page. They land in a NEW conversation that already holds
 * the page as a composer chip, under the Rayhan lockup with a line in Rayhan's
 * voice — «اش بتسأل عن هذا الحكم: … من الدائرة التجارية بديوان المظالم».
 *
 * How it is wired, end to end:
 *
 *   1. Every library signup CTA still sends `?next=<the page>` — untouched.
 *   2. Where a fresh session resolves its landing (`LoginForm.resolveLanding`,
 *      `/auth/callback`), `carryLanding()` turns a library-document `next` into
 *      `/chat?from=<the page>`. Only for an UNSCOPED `next` (no `?u=`): a scoped
 *      one is a session-expiry return, and that reader goes back to their page.
 *   3. `AuthGuard` sees `/chat?from=…`, creates the conversation, carries the
 *      page and sets the greeting (`chat-store.libraryGreeting`).
 *   4. `MessageList`'s empty state renders `LibraryGreeting` for that one
 *      conversation. The line is SCREEN-ONLY: never saved as a message, so no
 *      agent ever sees it.
 *
 * Riding the URL (not sessionStorage) is what makes this survive an email
 * confirmation link opened in a new tab — the case sessionStorage loses.
 *
 * Deliberately dependency-free apart from `safe-next` (itself dependency-free):
 * the route handler imports it.
 */

import { DEFAULT_NEXT, safeNext } from "@/lib/safe-next";
import type { LibraryItemPageType } from "@/types";

/** `/chat?from=` — the library page a fresh session should carry. */
export const CARRY_PARAM = "from";

export interface LibraryCarryTarget {
  /** Decoded pathname of the library page — no query, no fragment. */
  path: string;
  pageType: LibraryItemPageType;
  /** Public slug; for an `article` the composite `{reg_slug}/{article_slug}`. */
  pageId: string;
}

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

/** Pathname only (query and fragment cut), decoded, no trailing slash. */
export function carryPathname(raw: string): string {
  const queryAt = raw.indexOf("?");
  const hashAt = raw.indexOf("#");
  const cut = [queryAt, hashAt].filter((i) => i >= 0).sort((a, b) => a - b)[0];
  const path = safeDecode(cut === undefined ? raw : raw.slice(0, cut));
  return path.length > 1 && path.endsWith("/") ? path.slice(0, -1) : path;
}

/**
 * Second segments that are listing pages, not documents, on the wings below:
 * `/regulations/page/2`, `/judgments/courts/…`, `/blog/subjects`.
 */
const NON_DOCUMENT_SEGMENTS = new Set(["page", "courts", "subjects"]);

/**
 * The carryable library document a path points at, or null.
 *
 * Only the five page types the backend can attach
 * (`library_item_service.SUPPORTED_PAGE_TYPES`). Circulars, forms and
 * calculators have no grounder behind them, so their readers keep returning to
 * the page — a landing that 400s in Arabic is worse than no change.
 */
export function libraryCarryFromPath(raw: string | null | undefined): LibraryCarryTarget | null {
  if (!raw) return null;
  const path = carryPathname(raw);
  const segs = path.split("/").filter(Boolean);
  const [wing, first, second] = segs;
  if (!wing || !first || NON_DOCUMENT_SEGMENTS.has(first)) return null;

  if (wing === "regulations") {
    if (segs.length === 2) return { path, pageType: "regulation", pageId: first };
    if (segs.length === 3 && second) {
      return { path, pageType: "article", pageId: `${first}/${second}` };
    }
    return null;
  }
  if (segs.length !== 2) return null;
  if (wing === "judgments") return { path, pageType: "judgment", pageId: first };
  if (wing === "compliance") return { path, pageType: "compliance", pageId: first };
  if (wing === "blog") return { path, pageType: "blog", pageId: first };
  return null;
}

/**
 * Where a fresh, UNSCOPED session lands: a library document becomes
 * `/chat?from=<page>`; everything else is returned unchanged.
 *
 * `next` must already be the output of `safeNext` / `nextForIdentity`.
 */
export function carryLanding(next: string): string {
  if (next === DEFAULT_NEXT) return next;
  const target = libraryCarryFromPath(next);
  if (!target) return next;
  return `/chat?${CARRY_PARAM}=${encodeURIComponent(target.path)}`;
}

/**
 * Read `?from=` off a `/chat` URL's query string. Attacker-controlled like
 * `next`, so it passes the same allowlist and must point at a carryable page.
 */
export function readCarryFrom(search: string): LibraryCarryTarget | null {
  const raw = new URLSearchParams(search).get(CARRY_PARAM);
  if (!raw) return null;
  const safe = safeNext(raw);
  if (safe === DEFAULT_NEXT) return null;
  return libraryCarryFromPath(safe);
}

// ------------------------------------------------------------------
// The greeting line
// ------------------------------------------------------------------

const GREETING_LEAD: Record<LibraryItemPageType, string> = {
  regulation: "اش بتسأل عن هذا النظام",
  article: "اش بتسأل عن هذه المادة",
  judgment: "اش بتسأل عن هذا الحكم",
  blog: "اش بتسأل عن هذه المدونة",
  compliance: "اش بتسأل عن هذا الدليل",
};

export function greetingLead(pageType: LibraryItemPageType): string {
  return GREETING_LEAD[pageType];
}

/** Umbrella bodies whose sub-unit reads «… بـ<umbrella>» in a sentence. */
const UMBRELLA_BODIES = ["ديوان المظالم", "هيئة الزكاة والضريبة"];

/**
 * The court as it should read after «من» in the greeting.
 *
 * `cases.court` is stored three ways (measured 2026-12-06):
 *   «ديوان المظالم — الدائرة التجارية»  → «الدائرة التجارية بديوان المظالم»
 *   «التجارية» / «العامة» (bare)        → «المحكمة التجارية» / «المحكمة العامة»
 *   anything else                        → as stored
 */
export function courtPhrase(raw: string | null | undefined): string | null {
  const court = (raw ?? "").trim();
  if (!court) return null;

  const parts = court.split(/\s+—\s+/).map((p) => p.trim()).filter(Boolean);
  if (
    parts.length === 2 &&
    UMBRELLA_BODIES.includes(parts[0]) &&
    /^(الدائرة|اللجنة)/.test(parts[1])
  ) {
    return `${parts[1]} ب${parts[0]}`;
  }

  if (parts.length === 1 && /^ال\S+$/.test(court) && !/(محكمة|لجنة|هيئة|ديوان)/.test(court)) {
    return `المحكمة ${court}`;
  }

  return court;
}
