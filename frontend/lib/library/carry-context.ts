/**
 * The library page an anonymous reader was last on — title and court — kept so
 * the post-signup greeting can name it (see `lib/library/carry.ts`).
 *
 * The landing itself rides the URL (`/chat?from=<path>`); this only ENRICHES
 * it. Without it the conversation still opens with the page attached, and the
 * greeting takes the chip's title once the attach POST returns — it just can't
 * name the court.
 *
 * localStorage, not sessionStorage: an email-confirmation link opens in a NEW
 * tab, which starts with an empty sessionStorage. Nothing here is private — a
 * public page's path, heading and court — and it is matched on the exact path,
 * so a stale entry can only ever decorate the page it was written for.
 */

import type { LibraryItemPageType } from "@/types";
import { carryPathname } from "@/lib/library/carry";

const KEY = "rayhan_library_carry_ctx";
/** Long enough to cover a confirmation email read the next morning. */
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

export interface LibraryCarryContext {
  path: string;
  pageType: LibraryItemPageType;
  pageId: string;
  title: string | null;
  /** Judgments only: the raw `court` string. */
  source: string | null;
  at: number;
}

export function stashLibraryCarryContext(ctx: Omit<LibraryCarryContext, "at">): void {
  try {
    localStorage.setItem(
      KEY,
      JSON.stringify({ ...ctx, path: carryPathname(ctx.path), at: Date.now() }),
    );
  } catch {
    // Storage unavailable — the greeting falls back to the chip's title.
  }
}

/**
 * The stashed context IF it was written for this page and is still fresh —
 * matched on the path (the `?from=` landing) or on `(pageType, pageId)` (an
 * explicit «تحدّث مع ريحان» intent, which carries no path).
 */
export function readLibraryCarryContext(
  match: { path: string } | { pageType: LibraryItemPageType; pageId: string },
): LibraryCarryContext | null {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<LibraryCarryContext>;
    if (
      typeof parsed?.at !== "number" ||
      Date.now() - parsed.at > MAX_AGE_MS ||
      typeof parsed.path !== "string" ||
      typeof parsed.pageType !== "string" ||
      typeof parsed.pageId !== "string"
    ) {
      return null;
    }
    const matches =
      "path" in match
        ? parsed.path === carryPathname(match.path)
        : parsed.pageType === match.pageType && parsed.pageId === match.pageId;
    if (!matches) return null;
    return {
      path: parsed.path,
      pageType: parsed.pageType as LibraryItemPageType,
      pageId: parsed.pageId,
      title: typeof parsed.title === "string" ? parsed.title : null,
      source: typeof parsed.source === "string" ? parsed.source : null,
      at: parsed.at,
    };
  } catch {
    return null;
  }
}
