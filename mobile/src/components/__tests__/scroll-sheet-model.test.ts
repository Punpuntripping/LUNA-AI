/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { SCROLL_SHEET_MAX_RATIO, SCROLL_SHEET_MIN_RATIO, scrollSheetHeight } from "../scroll-sheet-model";

// An 800 dp window: the panel (frame included) lives in [400, 560].
const base = { window: 800, frame: 66, header: 52, footer: 61, content: 0 };
const MIN_INNER = 400 - 66;
const MAX_INNER = 560 - 66;

describe("scrollSheetHeight", () => {
  test("the owner's bounds: 50% and 70%", () => {
    assert.equal(SCROLL_SHEET_MIN_RATIO, 0.5);
    assert.equal(SCROLL_SHEET_MAX_RATIO, 0.7);
  });

  test("nothing measured yet → the panel sits at 50%", () => {
    assert.equal(scrollSheetHeight({ ...base, header: 0, footer: 0 }), MIN_INNER);
    assert.equal(scrollSheetHeight(base), MIN_INNER);
  });

  test("a short body stays at 50% (the footer pinned at the bottom)", () => {
    assert.equal(scrollSheetHeight({ ...base, content: 120 }), MIN_INNER);
  });

  test("a body between the bounds gets exactly what it needs", () => {
    assert.equal(scrollSheetHeight({ ...base, content: 300 }), 52 + 300 + 61);
  });

  test("a long body grows to 70% and scrolls inside", () => {
    assert.equal(scrollSheetHeight({ ...base, content: 5_000 }), MAX_INNER);
  });

  test("the frame (grabber, paddings, bottom safe area) counts towards the bounds", () => {
    const noInset = scrollSheetHeight({ ...base, frame: 32, content: 5_000 });
    const withInset = scrollSheetHeight({ ...base, frame: 32 + 34, content: 5_000 });
    assert.equal(noInset - withInset, 34);
    assert.equal(withInset + 32 + 34, Math.round(800 * 0.7));
  });

  test("fractional content rounds up — never a half-pixel scroll", () => {
    assert.equal(scrollSheetHeight({ ...base, content: 300.2 }), 52 + 301 + 61);
  });

  test("odd window heights round the bounds", () => {
    assert.equal(scrollSheetHeight({ ...base, window: 851, content: 0 }), Math.round(851 * 0.5) - 66);
    assert.equal(scrollSheetHeight({ ...base, window: 851, content: 9_999 }), Math.round(851 * 0.7) - 66);
  });

  test("never shorter than the pinned rows (tiny window, large font scale)", () => {
    assert.equal(scrollSheetHeight({ window: 200, frame: 66, header: 90, footer: 80, content: 400 }), 170);
  });

  test("non-finite or negative measures count as 0", () => {
    assert.equal(scrollSheetHeight({ ...base, content: Number.NaN }), MIN_INNER);
    assert.equal(scrollSheetHeight({ ...base, content: -40 }), MIN_INNER);
    assert.equal(scrollSheetHeight({ ...base, header: Number.POSITIVE_INFINITY, content: 300 }), 61 + 300);
    assert.equal(scrollSheetHeight({ window: Number.NaN, frame: 0, header: 0, footer: 0, content: 0 }), 0);
  });
});
