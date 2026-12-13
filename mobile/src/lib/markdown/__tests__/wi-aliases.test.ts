/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";

import type { Token } from "marked";

import { lexMarkdown } from "../../../components/markdown/adapters/marked/lex";
import { prepareMarkdown } from "../../../components/markdown/prepare";
import { findWiAliases, splitWiAliases, wiLinkLabel } from "../wi-aliases";

// «البحث التكميلي» (supplementary_search.md §8.3, D20): «WI-1» in a report's
// text links to that card — the phone's version of the web's
// remark-wi-links test.

/** Arabic-Indic digits built from code points (the lint bans the literals). */
const ar = (n: number) => String.fromCharCode(0x0660 + n);
const fa = (n: number) => String.fromCharCode(0x06f0 + n);

// --- grammar ---------------------------------------------------------------

test("finds WI-n and WI_n with their offsets, as written", () => {
  const text = "كما ظهر لنا في WI-1، وفي WI_12 أيضاً.";
  assert.deepEqual(
    findWiAliases(text).map((m) => [m.raw, m.seq, text.slice(m.start, m.end)]),
    [
      ["WI-1", 1, "WI-1"],
      ["WI_12", 12, "WI_12"],
    ],
  );
});

test("Arabic letters may touch the alias; a Latin letter, digit or _ may not", () => {
  assert.deepEqual(findWiAliases("وWI-3").map((m) => m.seq), [3]);
  assert.deepEqual(findWiAliases("بـWI-5في").map((m) => m.seq), [5]);
  assert.deepEqual(findWiAliases("(WI-4)").map((m) => m.seq), [4]);
  assert.deepEqual(findWiAliases("WI-1,WI-2. WI-6").map((m) => m.seq), [1, 2, 6]);
  assert.deepEqual(findWiAliases("SWI-1 x_WI-2 9WI-3 WI-1WI-2 WI-7a WI-12a WI-8_"), []);
});

test("not an alias: lower case, no number, zero, other separators", () => {
  assert.deepEqual(findWiAliases("wi-1 Wi-1 WI- WI-x WI-0 WI 1 WI1 WI·1"), []);
});

test("Arabic-Indic digits are read as their number", () => {
  const text = `في WI-${ar(1)}${ar(2)} و WI_${fa(3)}`;
  assert.deepEqual(findWiAliases(text).map((m) => m.seq), [12, 3]);
});

// --- only a card that exists links -----------------------------------------

const cards = new Map([
  [1, "item-1"],
  [2, "item-2"],
]);
const resolve = (seq: number) => cards.get(seq) ?? null;

test("cut at the aliases that have a card; the rest stays text", () => {
  assert.deepEqual(splitWiAliases("كما في WI-1، لا WI-9، وWI_2.", resolve), [
    { text: "كما في " },
    { text: "WI-1", seq: 1, itemId: "item-1" },
    { text: "، لا WI-9، و" },
    { text: "WI_2", seq: 2, itemId: "item-2" },
    { text: "." },
  ]);
});

test("nothing to link → the text as one piece", () => {
  assert.deepEqual(splitWiAliases("لا بطاقة WI-9", resolve), [{ text: "لا بطاقة WI-9" }]);
  assert.deepEqual(splitWiAliases("بلا رمز", resolve), [{ text: "بلا رمز" }]);
  assert.deepEqual(splitWiAliases("WI-1", resolve), [{ text: "WI-1", seq: 1, itemId: "item-1" }]);
});

test("the link's accessible name", () => {
  assert.equal(wiLinkLabel(3), "افتح WI-3");
});

// --- what the renderer sees (marked) ----------------------------------------

/** The aliases in the plain text runs the inline renderer would link: leaf
 *  `text` tokens, never inside a link (inline, reference, autolink) or code. */
function linkable(md: string): string[] {
  const out: string[] = [];
  const walk = (tokens: Token[] | undefined) => {
    for (const t of tokens ?? []) {
      if (t.type === "link" || t.type === "codespan" || t.type === "code") continue;
      const rec = t as Token & {
        tokens?: Token[];
        items?: Token[];
        header?: { tokens: Token[] }[];
        rows?: { tokens: Token[] }[][];
      };
      if (t.type === "text" && !rec.tokens?.length) {
        for (const m of findWiAliases((t as Token & { text: string }).text)) out.push(m.raw);
      }
      walk(rec.tokens);
      walk(rec.items);
      for (const cell of rec.header ?? []) walk(cell.tokens);
      for (const row of rec.rows ?? []) for (const cell of row) walk(cell.tokens);
    }
  };
  walk(lexMarkdown(prepareMarkdown(md)));
  return out;
}

test("an alias reaches the renderer whole, WI_n included", () => {
  assert.deepEqual(linkable("في WI-1، لكن WI_2 قرّر"), ["WI-1", "WI_2"]);
  assert.deepEqual(linkable("WI_1 و WI_2"), ["WI_1", "WI_2"]);
});

test("inside emphasis, lists, table cells and headings", () => {
  assert.deepEqual(linkable("**في WI-1**"), ["WI-1"]);
  assert.deepEqual(linkable("- بند WI-2"), ["WI-2"]);
  assert.deepEqual(linkable("| أ |\n|---|\n| WI-3 |"), ["WI-3"]);
  assert.deepEqual(linkable("## خلاصة WI-4"), ["WI-4"]);
});

test("citations beside it stay citations", () => {
  assert.deepEqual(linkable("WI-1 قرّر [3] و[4][17]"), ["WI-1"]);
});

test("code is never touched", () => {
  assert.deepEqual(linkable("`WI-1`"), []);
  assert.deepEqual(linkable("```\nWI-1\n```"), []);
});

test("the text of a link is never touched (inline, reference, autolink)", () => {
  assert.deepEqual(linkable("[انظر WI-1](https://example.com/a)"), []);
  assert.deepEqual(linkable("[WI-2][r]\n\n[r]: https://example.com/b"), []);
  assert.deepEqual(linkable("https://example.com/WI-3"), []);
});
