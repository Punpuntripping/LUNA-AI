/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { Token } from "marked";

import { lexMarkdown } from "../../../components/markdown/adapters/marked/lex";
import { prepareMarkdown } from "../../../components/markdown/prepare";
import { fileRefFromHref, fileRefHref, linkifyFileRefs } from "../file-refs";

// The report's file-ref tags (`[F1·S7]` / `[F1]`) become `fileref:` links —
// the phone's version of the web's remark-file-refs test — while library `[n]`
// citations stay `cite:` links (aggregator_file_refs.md §4.6, D11–D12).

/** Arabic-Indic digits built from code points (the lint bans the literals). */
const ar = (n: number) => String.fromCharCode(0x0660 + n);

/** Every link href in the lexed markdown, in order (paragraphs, lists, tables). */
function hrefs(md: string, fileRefs = true): string[] {
  const out: string[] = [];
  const walk = (tokens: Token[] | undefined) => {
    for (const t of tokens ?? []) {
      if (t.type === "link") out.push((t as Token & { href: string }).href);
      const rec = t as Token & { tokens?: Token[]; items?: Token[]; header?: { tokens: Token[] }[]; rows?: { tokens: Token[] }[][] };
      walk(rec.tokens);
      walk(rec.items);
      for (const cell of rec.header ?? []) walk(cell.tokens);
      for (const row of rec.rows ?? []) for (const cell of row) walk(cell.tokens);
    }
  };
  walk(lexMarkdown(prepareMarkdown(md, fileRefs)));
  return out;
}

describe("fileRefHref / fileRefFromHref", () => {
  test("round trip on canonical refs only", () => {
    assert.equal(fileRefHref("F1.S7"), "fileref:F1.S7");
    assert.equal(fileRefFromHref("fileref:F1.S7"), "F1.S7");
    assert.equal(fileRefFromHref(" fileref:F2 "), "F2");
    assert.equal(fileRefFromHref("fileref:F0"), null);
    assert.equal(fileRefFromHref("fileref:F01.S7"), null);
    assert.equal(fileRefFromHref("fileref:f1.s7"), null);
    assert.equal(fileRefFromHref("cite:3"), null);
    assert.equal(fileRefFromHref("https://rayhanai.com"), null);
  });
});

describe("linkifyFileRefs", () => {
  test("a section tag and a document tag become links; [n] stays a cite", () => {
    assert.deepEqual(hrefs("نص «لم يقدّم» [F1·S7] ويخالف المادة 77 [3]، وانظر [F2]."), [
      "fileref:F1.S7",
      "cite:3",
      "fileref:F2",
    ]);
  });

  test("library groups and Arabic-Indic numbers are untouched", () => {
    assert.deepEqual(hrefs(`انظر [4,17] و[${ar(4)}].`), ["cite:4", "cite:17", "cite:4"]);
    assert.equal(linkifyFileRefs("انظر [4,17]."), "انظر [4,17].");
  });

  test("variants map to the canonical ref", () => {
    assert.deepEqual(hrefs("أ [f-1-s07] ب [F1.S9] ج [F 2] د [F1:S3]"), [
      "fileref:F1.S7",
      "fileref:F1.S9",
      "fileref:F2",
      "fileref:F1.S3",
    ]);
    assert.deepEqual(hrefs(`أ [F${ar(3)}·S${ar(7)}]`), ["fileref:F3.S7"]);
  });

  test("the old D and WI forms are plain text", () => {
    assert.deepEqual(hrefs("أ [D1·S7] ب [D2] ج [WI-1·S7] د [WI-2]"), []);
  });

  test("one bracket with two refs: two links", () => {
    assert.equal(
      linkifyFileRefs("انظر [F1·S7، F1·S9]."),
      "انظر [F1.S7](fileref:F1.S7)[F1.S9](fileref:F1.S9).",
    );
  });

  test("side-by-side tags (and a tag before a citation) are not reference links", () => {
    assert.deepEqual(hrefs("نص [F1·S7][F1·S9] و[F2][4]"), ["fileref:F1.S7", "fileref:F1.S9", "fileref:F2", "cite:4"]);
  });

  test("inside emphasis, lists, headings and table cells", () => {
    assert.deepEqual(hrefs("**قال [F1·S2]**"), ["fileref:F1.S2"]);
    assert.deepEqual(hrefs("- بند [F2·S3]"), ["fileref:F2.S3"]);
    assert.deepEqual(hrefs("### عنوان [F1·S5]"), ["fileref:F1.S5"]);
    assert.deepEqual(hrefs("| أ | ب |\n|---|---|\n| [F1·S4] | [F1·S4، F2] |"), [
      "fileref:F1.S4",
      "fileref:F1.S4",
      "fileref:F2",
    ]);
  });

  test("code is never touched", () => {
    const md = "`[F1·S7]`\n\n```\n[F1·S7]\n```\n\n~~~\n[F2]\n~~~";
    assert.equal(linkifyFileRefs(md), md);
    assert.equal(linkifyFileRefs("قبل `[F1·S7]` بعد [F2]"), "قبل `[F1·S7]` بعد [F2](fileref:F2)");
  });

  test("markdown syntax is left alone: link text, definition, escape, image, nested bracket", () => {
    const kept = ["[F1·S7](https://x.y)", "[F1·S7]: https://x.y", "\\[F1·S7]", "![F1](a.png)", "[[F1·S7]]", "[F1·S7][a]"];
    for (const md of kept) assert.equal(linkifyFileRefs(md), md, md);
  });

  test("idempotent, and a no-op without brackets", () => {
    const once = linkifyFileRefs("نص [F1·S7، F1·S9] و[F2].");
    assert.equal(linkifyFileRefs(once), once);
    assert.equal(linkifyFileRefs("بلا وسوم"), "بلا وسوم");
  });

  test("without a file-ref host the markdown is prepared exactly as before", () => {
    const md = "نص [F1·S7] و[3]";
    assert.equal(prepareMarkdown(md), "نص [F1·S7] و[[3]](cite:3)");
    assert.deepEqual(hrefs(md, false), ["cite:3"]);
  });
});
