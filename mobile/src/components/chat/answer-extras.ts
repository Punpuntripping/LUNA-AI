import { withQuoteRefs, type QuoteRef } from "@contracts";

// Pure rules of an assistant answer's extras (web MessageBubble.tsx): the OCR
// page-budget notices above it, what a tap on `[n]` does, and what نسخ copies.

/** `metadata.ocr_notices` (persisted, arrives with the refetch at done): the
 *  non-blank strings, as sent; anything else drops. */
export function ocrNoticeLines(raw: unknown): string[] {
  return Array.isArray(raw) ? raw.filter((n): n is string => typeof n === "string" && n.trim() !== "") : [];
}

export type CitationPress = { kind: "quote"; quote: QuoteRef } | { kind: "source"; target: string };

/**
 * What a tap on `[n]` opens. A reply built from a prior report carries
 * `quote_refs`: then every `[n]` is a quote marker (the web's `renderCitation`
 * wins over `onCitationClick`) — the quote opens in place, a number it does not
 * hold is inert. Otherwise `[n]` opens reference n of the turn's `agent_search`
 * output (`target`, K2), and is inert without one.
 */
export function citationPress(n: number, quoteRefs: readonly QuoteRef[], target: string | null): CitationPress | null {
  if (quoteRefs.length > 0) {
    const quote = quoteRefs.find((r) => r.n === n);
    return quote ? { kind: "quote", quote } : null;
  }
  return target ? { kind: "source", target } : null;
}

/** Whether `[n]` gets a press handler at all. */
export function citationsPressable(quoteRefs: readonly QuoteRef[], target: string | null): boolean {
  return quoteRefs.length > 0 || target !== null;
}

/** What نسخ copies: the live text while it streams; settled, the reply with
 *  the quotes its `[n]` open, so a pasted number still points at something. */
export function answerCopyText(content: string, streaming: boolean, quoteRefs: QuoteRef[]): string {
  return streaming ? content : withQuoteRefs(content, quoteRefs);
}
