/**
 * remark plugin: turn a workspace alias written in a report's text (``WI-3``,
 * also ``WI_3``) into a ``<abbr data-wi="3">`` hast element whose text child is
 * the alias as written. ``MarkdownRenderer`` dispatches it to its ``wiLinks``
 * prop, which links it to that card in the pane — or prints the text when the
 * conversation has no such card (plan ``.claude/plans/supplementary_search.md``
 * §8.3, D20: «كما ظهر لنا في WI-1»).
 *
 * Same approach as ``remark-citations.ts`` / ``remark-file-refs.ts``: an AST
 * pass reaches every container (paragraphs, lists, table cells, emphasis,
 * headings) without per-container overrides. Code is never touched — inline
 * code and fences carry their text on ``value``, not as ``text`` children.
 * Unlike those two, this pass also leaves the text of links alone (a link
 * inside a link is invalid, and the author already chose that target), and
 * the text inside a file-ref element.
 *
 * Only ``MarkdownRenderer`` with ``wiLinks`` registers it, so every other
 * surface (chat bubbles, notes, the public pages) keeps its exact output.
 *
 * ``<abbr>`` because react-markdown dispatches by HTML element name and nothing
 * else in a markdown body produces one (raw HTML is printed as text, GFM never
 * emits it; ``<cite>`` and ``<data>`` are taken by the two plugins above).
 *
 * Grammar: ``WI`` (upper case), ``-`` or ``_``, then the card's ``wi_seq``. Not
 * glued to a Latin letter, digit or ``_`` (``SWI-1`` / ``x_WI-1`` / ``WI-1a``
 * are not aliases); Arabic letters around it are fine («وWI-1»). Arabic-Indic
 * digits are accepted and normalised, as ``remark-citations`` does — the model
 * slips into them in Arabic prose. No lookbehind: older iOS Safari throws on
 * one at parse time, which would take the whole renderer down.
 */

import type { Plugin } from "unified";
import type { Root, RootContent } from "mdast";
import { visit, SKIP } from "unist-util-visit";

/** What ``MarkdownRenderer`` needs to link a ``WI-n`` (both must be identity-stable). */
export interface WiLinks {
  /** The card's item id for ``wi_seq``, or ``null`` when there is none to open. */
  resolve(seq: number): string | null;
  /** Open that card in the workspace pane. */
  open(itemId: string): void;
}

/** The hast tag name the plugin emits (and ``MarkdownRenderer`` overrides). */
export const WI_LINK_ELEMENT = "abbr";

/** The hast property carrying the normalised ``wi_seq``. */
export const WI_LINK_PROPERTY = "data-wi";

// Group 1: the one character before the alias (or the empty start) — the
// lookbehind stand-in. Group 2: the alias as written. Group 3: its number,
// which must not run on into a Latin letter or ``_`` («WI-1a» is not one).
// The digits in the lookahead stop a backtrack from cutting «WI-12a» to «WI-1».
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
  /** Its ``wi_seq`` (ASCII-normalised). */
  seq: number;
}

/** Every ``WI-n`` / ``WI_n`` alias in ``text``, in order. */
export function findWiAliases(text: string): WiAliasMatch[] {
  if (!text || !text.includes("WI")) return [];
  const out: WiAliasMatch[] = [];
  WI_ALIAS_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = WI_ALIAS_RE.exec(text)) !== null) {
    const seq = Number.parseInt(toAsciiDigits(match[3]), 10);
    const start = match.index + match[1].length;
    if (Number.isFinite(seq) && seq > 0) {
      out.push({ start, end: start + match[2].length, raw: match[2], seq });
    }
  }
  return out;
}

/** The ``wi_seq`` a ``<abbr data-wi>`` element carries, or ``null``. */
export function wiSeqFromProperties(
  properties: Record<string, unknown> | undefined,
): number | null {
  // hast may hold a data-* attribute dash-cased (as written in hProperties)
  // or camelized — read both, as the ``cite`` override does.
  const raw = properties?.[WI_LINK_PROPERTY] ?? properties?.dataWi;
  const seq =
    typeof raw === "number" ? raw : Number.parseInt(String(raw ?? ""), 10);
  return Number.isFinite(seq) && seq > 0 ? seq : null;
}

/** The link's accessible name — «افتح WI-3», whatever form the text used. */
export function wiLinkAriaLabel(seq: number): string {
  return `افتح WI-${seq}`;
}

// Containers whose text is never rewritten: an existing link's label, and the
// text a file-ref element prints (``remarkFileRefs``). Our own nodes too, so a
// second run over the tree is a no-op.
const SKIPPED_PARENTS: ReadonlySet<string> = new Set([
  "link",
  "linkReference",
  "fileRef",
  "wiLink",
]);

export const remarkWiLinks: Plugin<[], Root> = () => (tree) => {
  visit(tree, (node, index, parent) => {
    if (SKIPPED_PARENTS.has(node.type as string)) return SKIP;
    if (node.type !== "text" || !parent || index == null) return;

    const value = node.value;
    const aliases = findWiAliases(value);
    if (aliases.length === 0) return;

    const next: RootContent[] = [];
    let last = 0;
    for (const alias of aliases) {
      if (alias.start > last) {
        next.push({ type: "text", value: value.slice(last, alias.start) });
      }
      next.push({
        // Custom mdast node — mdast-util-to-hast honours data.hName /
        // data.hProperties and keeps the text child, so a renderer that does
        // not link it still prints the alias exactly as written.
        type: "wiLink",
        data: {
          hName: WI_LINK_ELEMENT,
          hProperties: { [WI_LINK_PROPERTY]: String(alias.seq) },
        },
        children: [{ type: "text", value: alias.raw }],
      } as unknown as RootContent);
      last = alias.end;
    }
    if (last < value.length) {
      next.push({ type: "text", value: value.slice(last) });
    }

    parent.children.splice(index, 1, ...next);
    // Skip the inserted siblings so visit doesn't re-process them.
    return [SKIP, index + next.length];
  });
};
