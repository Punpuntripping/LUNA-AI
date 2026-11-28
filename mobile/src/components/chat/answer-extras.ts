import { withQuoteRefs, type QuoteRef } from "@contracts";

// Pure rules of an assistant answer's extras (web MessageBubble.tsx): the OCR
// page-budget notices above it, what a tap on `[n]` does, and what نسخ copies.

/** `metadata.ocr_notices` (persisted, arrives with the refetch at done): the
 *  non-blank strings, as sent; anything else drops. */
export function ocrNoticeLines(raw: unknown): string[] {
  return Array.isArray(raw) ? raw.filter((n): n is string => typeof n === "string" && n.trim() !== "") : [];
}

export type CitationPress =
  | { kind: "quote"; quote: QuoteRef }
  | { kind: "source"; target: string }
  /** Paid-only sources: the report itself, not its reference n. */
  | { kind: "report"; target: string };

/**
 * What a tap on `[n]` opens. A reply built from a prior report carries
 * `quote_refs`: then every `[n]` is a quote marker (the web's `renderCitation`
 * wins over `onCitationClick`) — the quote opens in place, a number it does not
 * hold is inert. Otherwise `[n]` opens reference n of the turn's `agent_search`
 * output (`target`, K2), and is inert without one. With paid-only sources
 * (`sourcesLocked`, free / marketing plan) there is no reference to open: the
 * report opens instead — the web's `[n]` opens the pane on the item, and its
 * «المراجع» there is the locked box.
 */
export function citationPress(
  n: number,
  quoteRefs: readonly QuoteRef[],
  target: string | null,
  sourcesLocked = false,
): CitationPress | null {
  if (quoteRefs.length > 0) {
    const quote = quoteRefs.find((r) => r.n === n);
    return quote ? { kind: "quote", quote } : null;
  }
  if (!target) return null;
  return sourcesLocked ? { kind: "report", target } : { kind: "source", target };
}

/** Whether `[n]` gets a press handler at all. */
export function citationsPressable(quoteRefs: readonly QuoteRef[], target: string | null): boolean {
  return quoteRefs.length > 0 || target !== null;
}

/** Whether THIS `[n]` opens something — `false` draws the muted, inert marker
 *  (web QuoteRefMarker with no quote behind the number = a plain CitationMarker). */
export function citationPressableAt(n: number, quoteRefs: readonly QuoteRef[], target: string | null): boolean {
  return citationPress(n, quoteRefs, target) !== null;
}

/** `[n]`'s accessible name: a quote marker «عرض المرجع رقم n» (web
 *  QuoteRefMarker), any other «فتح المرجع رقم n» (web CitationMarker). */
export function citationLabel(n: number, quoteRefs: readonly QuoteRef[]): string {
  return quoteRefs.some((r) => r.n === n) ? `عرض المرجع رقم ${n}` : `فتح المرجع رقم ${n}`;
}

/**
 * The cards «افتح …» opens under a reply (web MessageBubble `openIds`): this
 * turn's own outputs, then the earlier ones the reply leans on
 * (`referenced_item_ids` — a reply built from a prior report gets the same
 * green button, owner 2026-11-03), without repeats.
 */
export function openArtifactIds(
  artifactIds: readonly string[] | null | undefined,
  referencedIds: readonly string[] | null | undefined,
): string[] {
  const own = artifactIds ?? [];
  const referencedOnly = (referencedIds ?? []).filter((id) => !own.includes(id));
  return [...own, ...referencedOnly];
}

/** Which referenced ids a reply carries (web MessageList): the persisted
 *  column when it has any, else the live `referenced_existing_item` events. */
export function referencedIdsOf(persisted: readonly string[] | null | undefined, live: readonly string[] | null): readonly string[] | null {
  return persisted && persisted.length > 0 ? persisted : live;
}

/** What نسخ copies: the live text while it streams; settled, the reply with
 *  the quotes its `[n]` open, so a pasted number still points at something. */
export function answerCopyText(content: string, streaming: boolean, quoteRefs: QuoteRef[]): string {
  return streaming ? content : withQuoteRefs(content, quoteRefs);
}
