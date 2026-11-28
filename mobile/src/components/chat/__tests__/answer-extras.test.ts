/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { parseQuoteRefs } from "@contracts";

import {
  answerCopyText,
  citationLabel,
  citationPress,
  citationPressableAt,
  citationsPressable,
  ocrNoticeLines,
  openArtifactIds,
  referencedIdsOf,
} from "../answer-extras";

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

  test("paid-only sources: the report itself (web: the pane opens on the item), quotes unchanged", () => {
    assert.deepEqual(citationPress(2, [], "wi-1", true), { kind: "report", target: "wi-1" });
    assert.equal(citationPress(2, [], null, true), null);
    assert.deepEqual(citationPress(1, QUOTES, "wi-1", true), { kind: "quote", quote: QUOTES[0] });
    assert.equal(citationPress(2, QUOTES, "wi-1", true), null);
  });

  test("pressable with quotes or a target only", () => {
    assert.equal(citationsPressable(QUOTES, null), true);
    assert.equal(citationsPressable([], "wi-1"), true);
    assert.equal(citationsPressable([], null), false);
  });

  test("per number: a quote marker without its quote is the inert marker", () => {
    assert.equal(citationPressableAt(1, QUOTES, null), true);
    assert.equal(citationPressableAt(2, QUOTES, "wi-1"), false);
    assert.equal(citationPressableAt(2, [], "wi-1"), true);
    // No search output behind the turn: nothing opens (the muted marker).
    assert.equal(citationPressableAt(2, [], null), false);
  });

  test("label: «عرض المرجع رقم n» on a quote, the web's «فتح المرجع رقم n» otherwise", () => {
    assert.equal(citationLabel(1, QUOTES), "عرض المرجع رقم 1");
    assert.equal(citationLabel(2, QUOTES), "فتح المرجع رقم 2");
    assert.equal(citationLabel(2, []), "فتح المرجع رقم 2");
  });
});

describe("openArtifactIds (web MessageBubble openIds)", () => {
  test("own outputs first, then referenced ones not already there", () => {
    assert.deepEqual(openArtifactIds(["a", "b"], ["b", "c"]), ["a", "b", "c"]);
    assert.deepEqual(openArtifactIds(null, ["c"]), ["c"]);
    assert.deepEqual(openArtifactIds(["a"], undefined), ["a"]);
    assert.deepEqual(openArtifactIds(undefined, null), []);
  });

  test("referenced ids: the persisted column when it has any, else the live events", () => {
    assert.deepEqual(referencedIdsOf(["x"], ["y"]), ["x"]);
    assert.deepEqual(referencedIdsOf([], ["y"]), ["y"]);
    assert.deepEqual(referencedIdsOf(null, null), null);
  });

  test("referenced ids keep their identity — the «افتح …» memo (and its row) never churns on a re-render", () => {
    const persisted = ["x"];
    const live = ["y"];
    assert.equal(referencedIdsOf(persisted, live), persisted);
    assert.equal(referencedIdsOf(persisted, ["z"]), persisted);
    assert.equal(referencedIdsOf(null, live), live);
    assert.equal(referencedIdsOf([], live), live);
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
