import { fileRefFromHref } from "@/lib/markdown/file-refs";
import { isWebCheckoutUrl } from "@/purchases/web-checkout-links";

// Link rules for answer markdown — pure (no native imports, unit-tested under
// node). The browser itself opens in `open-external.ts`.

const CITE_RE = /^cite:(\d+)$/;

/** `cite:N` → N; anything else → null. */
export function citationNumber(href: string): number | null {
  const m = CITE_RE.exec(href.trim());
  if (!m) return null;
  const n = Number.parseInt(m[1], 10);
  return n > 0 ? n : null;
}

/** Only http(s) links open (in-app browser); every other scheme is dropped (plan K3). */
export function isExternalHref(href: string): boolean {
  return /^https?:\/\//i.test(href.trim());
}

/**
 * What a tap on a markdown link does:
 * - `citation` → the source reader for `[n]`;
 * - `fileRef` → a «من مستنداتك» tag (`fileref:F3.S7`, made by
 *   `linkifyFileRefs`): the host's chip, never a browser link;
 * - `checkout` → the web's /pricing or /pay page (P6): never the browser —
 *   the paywall when purchase entry points are visible, else plain text;
 * - `external` → the in-app browser;
 * - `none` → any other scheme: plain text, no link (K3).
 */
export type LinkTarget =
  | { kind: "citation"; n: number }
  | { kind: "fileRef"; ref: string }
  | { kind: "checkout" }
  | { kind: "external"; url: string }
  | { kind: "none" };

export function linkTarget(href: string): LinkTarget {
  const n = citationNumber(href);
  if (n !== null) return { kind: "citation", n };
  const ref = fileRefFromHref(href);
  if (ref !== null) return { kind: "fileRef", ref };
  if (!isExternalHref(href)) return { kind: "none" };
  if (isWebCheckoutUrl(href)) return { kind: "checkout" };
  return { kind: "external", url: href.trim() };
}

/** Bidi isolate: a `[4]` marker keeps its brackets on its number inside Arabic
 *  text (web CitationMarker: dir="ltr" + unicode-bidi:isolate). */
export const LRI = "⁦";
export const PDI = "⁩";
