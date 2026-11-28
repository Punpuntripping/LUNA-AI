import assert from "node:assert/strict";
import { test } from "node:test";

import { plainArticleText } from "../files";

/**
 * «الإحالات» — a pinned article's stored wording → the plain text both apps
 * show (port of the web's PinnedTexts helper).
 *
 * Run:  cd frontend && npx tsx --test lib/contracts/__tests__/*.test.ts
 */

test("the heading marks are dropped, the heading words kept", () => {
  assert.equal(
    plainArticleText("### المادة العشرون بعد المائة:\nللعامل الحق في الإجازة."),
    "المادة العشرون بعد المائة:\nللعامل الحق في الإجازة.",
  );
  assert.equal(plainArticleText("   ## المادة 77"), "المادة 77", "up to three leading spaces");
  assert.equal(plainArticleText("#المادة 5"), "المادة 5", "no space after the marks");
});

test("a run of blank lines becomes one line break", () => {
  assert.equal(plainArticleText("أولاً: كذا.\n\n\nثانياً: كذا."), "أولاً: كذا.\nثانياً: كذا.");
  assert.equal(plainArticleText("أ\n \t\n  \nب"), "أ\nب", "blank lines holding spaces or tabs too");
});

test("plain text passes through; a mid-line # is not a heading", () => {
  assert.equal(plainArticleText("نص المادة رقم #3 كما هو"), "نص المادة رقم #3 كما هو");
  assert.equal(plainArticleText("  \nنص\n  "), "نص");
  assert.equal(plainArticleText(""), "");
});

test("same output as the web helper on a stored article", () => {
  const stored = "### المادة السابعة والسبعون:\n\nإذا أنهي العقد لسبب غير مشروع.\n\n\nويراعى ما يأتي.";
  assert.equal(plainArticleText(stored), "المادة السابعة والسبعون:\nإذا أنهي العقد لسبب غير مشروع.\nويراعى ما يأتي.");
});
