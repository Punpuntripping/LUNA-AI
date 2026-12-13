import assert from "node:assert/strict";
import { test } from "node:test";

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown, { type Components } from "react-markdown";
import { unified } from "unified";
import remarkParse from "remark-parse";
import remarkGfm from "remark-gfm";
import remarkRehype from "remark-rehype";
import rehypeStringify from "rehype-stringify";

import { remarkCitations } from "../markdown/remark-citations";
import { remarkFileRefs } from "../markdown/remark-file-refs";
import {
  findWiAliases,
  remarkWiLinks,
  wiLinkAriaLabel,
  wiSeqFromProperties,
} from "../markdown/remark-wi-links";

/**
 * «البحث التكميلي» — a report naming an earlier card («كما ظهر لنا في WI-1»)
 * links that alias to the card (supplementary_search.md §8.3, D20). The
 * plugin turns `WI-n` / `WI_n` into `<abbr data-wi="n">`, in the chain
 * MarkdownRenderer runs with `wiLinks` (remark-gfm, citations, file refs, WI
 * links); code, link text and file-ref tags are never touched.
 *
 * Run:  cd frontend && npx tsx --test lib/__tests__/remark-wi-links.test.ts
 */

function html(md: string, withWiLinks = true): string {
  const chain = unified()
    .use(remarkParse)
    .use(remarkGfm)
    .use(remarkCitations)
    .use(remarkFileRefs);
  if (withWiLinks) chain.use(remarkWiLinks);
  return String(chain.use(remarkRehype).use(rehypeStringify).processSync(md));
}

// --- grammar ---------------------------------------------------------------

test("finds WI-n and WI_n with their offsets, as written", () => {
  const text = "كما ظهر لنا في WI-1، وفي WI_12 أيضاً.";
  const found = findWiAliases(text);
  assert.deepEqual(
    found.map((m) => [m.raw, m.seq, text.slice(m.start, m.end)]),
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
  // eslint-disable-next-line no-restricted-syntax -- the parser must ACCEPT the digits the model slips into
  assert.deepEqual(findWiAliases("في WI-١٢ و WI_۳").map((m) => m.seq), [12, 3]);
});

test("the data-wi property reads back in either hast form", () => {
  assert.equal(wiSeqFromProperties({ "data-wi": "7" }), 7);
  assert.equal(wiSeqFromProperties({ dataWi: 7 }), 7);
  assert.equal(wiSeqFromProperties({ "data-wi": "x" }), null);
  assert.equal(wiSeqFromProperties({ "data-wi": "0" }), null);
  assert.equal(wiSeqFromProperties(undefined), null);
  assert.equal(wiLinkAriaLabel(3), "افتح WI-3");
});

// --- the remark pass ---------------------------------------------------------

test("an alias becomes <abbr data-wi>, its text kept as written", () => {
  const out = html("كما ظهر لنا في WI-1، لكن WI_2 قرّر غير ذلك.");
  assert.match(out, /في <abbr data-wi="1">WI-1<\/abbr>، لكن <abbr data-wi="2">WI_2<\/abbr> قرّر/);
});

test("citations and file-ref chips are untouched beside it", () => {
  const out = html("في WI-1 تقرّر ذلك [3]، وانظر [F2·S7] و[4,17].");
  assert.match(out, /<abbr data-wi="1">WI-1<\/abbr>/);
  assert.match(out, /<cite data-n="3"><\/cite>/);
  assert.match(out, /<data value="F2\.S7">\[F2·S7\]<\/data>/);
  assert.match(out, /<cite data-n="4"><\/cite><cite data-n="17"><\/cite>/);
});

test("inside emphasis, lists, table cells and headings", () => {
  assert.match(html("**في WI-1**"), /<strong>في <abbr data-wi="1">WI-1<\/abbr><\/strong>/);
  assert.match(html("- بند WI-2"), /<li>بند <abbr data-wi="2">/);
  assert.match(html("| أ |\n|---|\n| WI-3 |"), /<td><abbr data-wi="3">WI-3<\/abbr><\/td>/);
  assert.match(html("## خلاصة WI-4"), /<h2>خلاصة <abbr data-wi="4">/);
});

test("code is never touched", () => {
  const out = html("`WI-1`\n\n```\nWI-2\n```");
  assert.doesNotMatch(out, /<abbr/);
  assert.match(out, /<code>WI-1<\/code>/);
});

test("the text of a link is never touched (inline, reference, autolink)", () => {
  assert.doesNotMatch(html("[انظر WI-1](https://example.com/a)"), /<abbr/);
  assert.doesNotMatch(html("[WI-2][r]\n\n[r]: https://example.com/b"), /<abbr/);
  assert.doesNotMatch(html("https://example.com/WI-3"), /<abbr/);
  // The text next to a link still is.
  assert.match(
    html("[هنا](https://example.com/c) وفي WI-4"),
    /<\/a> وفي <abbr data-wi="4">WI-4<\/abbr>/,
  );
});

test("without the plugin the output is today's", () => {
  const md = "في WI-1 تقرّر [3] وانظر [F2·S7].";
  const out = html(md, false);
  assert.doesNotMatch(out, /<abbr/);
  assert.match(out, /في WI-1 تقرّر <cite data-n="3"><\/cite>/);
});

test("a second run over the tree changes nothing", () => {
  const once = String(
    unified().use(remarkParse).use(remarkWiLinks).use(remarkWiLinks)
      .use(remarkRehype).use(rehypeStringify).processSync("في WI-1"),
  );
  assert.equal(once, "<p>في <abbr data-wi=\"1\">WI-1</abbr></p>");
});

// --- through react-markdown (what MarkdownRenderer's ``abbr`` receives) ------

function render(md: string, resolve: (seq: number) => string | null): string {
  // Mirrors MarkdownRenderer's ``abbr`` decision (link only when the card
  // resolves, else the text as written) with a plain marker element, so the
  // test pins what react-markdown hands the override, not the button's look.
  const components: Components = {
    abbr({ node, children }) {
      const seq = wiSeqFromProperties(
        (node as { properties?: Record<string, unknown> } | undefined)?.properties,
      );
      const itemId = seq != null ? resolve(seq) : null;
      if (!itemId) return createElement("span", { "data-plain": "" }, children);
      return createElement("button", { "data-item": itemId, "aria-label": wiLinkAriaLabel(seq!) }, children);
    },
  };
  return renderToStaticMarkup(
    createElement(
      ReactMarkdown,
      {
        remarkPlugins: [remarkGfm, remarkCitations, remarkFileRefs, remarkWiLinks],
        components,
      },
      md,
    ),
  );
}

test("react-markdown passes data-wi to the override; only resolved cards link", () => {
  const out = render("في WI-1 وWI-9", (seq) => (seq === 1 ? "item-1" : null));
  assert.match(out, /<button data-item="item-1" aria-label="افتح WI-1">WI-1<\/button>/);
  assert.match(out, /<span data-plain="">WI-9<\/span>/);
});
