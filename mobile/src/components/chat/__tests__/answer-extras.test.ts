/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { parseQuoteRefs } from "@contracts";

import { answerCopyText, citationPress, citationsPressable, ocrNoticeLines } from "../answer-extras";

const QUOTES = parseQuoteRefs([
  { n: 1, text: "نص المادة", source: "نظام التنفيذ — المادة 26", note: null },
  { n: 3, text: "نص آخر" },
]);

describe("ocrNoticeLines", () => {
  test("keeps non-blank strings as sent, drops the rest", () => {
    assert.deepEqual(ocrNoticeLines(["استخرجنا 100 صفحة من أصل 606", "  ", 7, null, "لم نستخرج «ملف»"]), [
      "استخرجنا 100 صفحة من أصل 606",
      "لم نستخرج «ملف»",
    ]);
  });

  test("absent or not a list → none", () => {
    assert.deepEqual(ocrNoticeLines(undefined), []);
    assert.deepEqual(ocrNoticeLines("نص"), []);
  });
});

describe("citationPress", () => {
  test("quote refs win: the quote opens, a number without one is inert", () => {
    assert.deepEqual(citationPress(1, QUOTES, "wi-1"), { kind: "quote", quote: QUOTES[0] });
    assert.equal(citationPress(2, QUOTES, "wi-1"), null);
  });

  test("no quotes: the search artifact's reference, else inert", () => {
    assert.deepEqual(citationPress(2, [], "wi-1"), { kind: "source", target: "wi-1" });
    assert.equal(citationPress(2, [], null), null);
  });

  test("pressable with quotes or a target only", () => {
    assert.equal(citationsPressable(QUOTES, null), true);
    assert.equal(citationsPressable([], "wi-1"), true);
    assert.equal(citationsPressable([], null), false);
  });
});

describe("answerCopyText", () => {
  test("settled: the reply, then each quote with its source", () => {
    assert.equal(
      answerCopyText("الجواب [1] [3]\n", false, QUOTES),
      "الجواب [1] [3]\n\n[1] «نص المادة»\n— نظام التنفيذ — المادة 26\n\n[3] «نص آخر»",
    );
  });

  test("streaming, or no quotes: the text as is", () => {
    assert.equal(answerCopyText("جزء [1]", true, QUOTES), "جزء [1]");
    assert.equal(answerCopyText("الجواب", false, []), "الجواب");
  });
});
