// «WI-3» in a report's text → a link to that card (the web's
// `frontend/lib/markdown/remark-wi-links.ts`, plan supplementary_search.md
// §8.3, D20: «كما ظهر لنا في WI-1»). Pure (no RN imports): unit-tested under node.
//
// Grammar, as the web: `WI` (upper case), `-` or `_`, then the card's `wi_seq`.
// Not glued to a Latin letter, digit or `_` (`SWI-1` / `x_WI-1` / `WI-1a` are
// not aliases); Arabic letters around it are fine («وWI-1»). Arabic-Indic
// digits are accepted and read as Latin — the model slips into them in Arabic
// prose. No lookbehind (the web's reason: old Safari; kept for parity).

/** What the renderer needs to link a «WI-n» (identity-stable: a memo dependency). */
export interface WiLinks {
  /** The card's item id for `wi_seq`, or `null` when there is none to open. */
  resolve(seq: number): string | null;
  /** Open that card. */
  open(itemId: string): void;
}

// Group 1: the one character before the alias (or the empty start) — the
// lookbehind stand-in. Group 2: the alias as written. Group 3: its number,
// which must not run on into a Latin letter or `_` («WI-1a» is not one).
const WI_ALIAS_RE =
  /(^|[^A-Za-z0-9_])(WI[-_]([0-9٠-٩۰-۹]+))(?![A-Za-z0-9_٠-٩۰-۹])/g;

function toAsciiDigits(value: string): string {
  let out = "";
  for (const ch of value) {
    const code = ch.codePointAt(0) ?? 0;
    if (code >= 0x0660 && code <= 0x0669) out += String(code - 0x0660);
    else if (code >= 0x06f0 && code <= 0x06f9) out += String(code - 0x06f0);
    else out += ch;
  }
  return out;
}

export interface WiAliasMatch {
  /** Offset of the alias in the scanned text (the prefix character excluded). */
  start: number;
  end: number;
  /** The alias as written («WI-3», «WI_3»). */
  raw: string;
  /** Its `wi_seq` (Latin digits). */
  seq: number;
}

/** Every `WI-n` / `WI_n` alias in `text`, in order. */
export function findWiAliases(text: string): WiAliasMatch[] {
  if (!text || !text.includes("WI")) return [];
  const out: WiAliasMatch[] = [];
  WI_ALIAS_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = WI_ALIAS_RE.exec(text)) !== null) {
    const seq = Number.parseInt(toAsciiDigits(match[3]), 10);
    const start = match.index + match[1].length;
    if (Number.isFinite(seq) && seq > 0) out.push({ start, end: start + match[2].length, raw: match[2], seq });
  }
  return out;
}

/** A piece of text: plain, or an alias that opens `itemId`. */
export type WiSegment = { text: string } | { text: string; seq: number; itemId: string };

/**
 * `text` cut at the aliases `resolve` finds a card for. An alias with no card
 * (deleted, or a wrong number) stays in the plain text — never a dead link.
 * One plain segment when there is nothing to link.
 */
export function splitWiAliases(text: string, resolve: (seq: number) => string | null): WiSegment[] {
  const out: WiSegment[] = [];
  let last = 0;
  for (const alias of findWiAliases(text)) {
    const itemId = resolve(alias.seq);
    if (!itemId) continue;
    if (alias.start > last) out.push({ text: text.slice(last, alias.start) });
    out.push({ text: alias.raw, seq: alias.seq, itemId });
    last = alias.end;
  }
  if (last < text.length || out.length === 0) out.push({ text: text.slice(last) });
  return out;
}

/** The link's accessible name — «افتح WI-3», whatever form the text used (web `wiLinkAriaLabel`). */
export function wiLinkLabel(seq: number): string {
  return `افتح WI-${seq}`;
}
