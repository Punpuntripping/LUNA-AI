import assert from "node:assert/strict";
import { test } from "node:test";

import { MARGIN, escapeEndsTour, placeCard } from "../tour-logic";

/**
 * The engine's pure decisions: which Escape ends the tour, and where the card
 * goes when it fits neither above nor below its anchor.
 *
 * Run:  cd frontend && npx tsx --test components/tour/__tests__/*.test.ts
 */

const ESC = { key: "Escape", isTrusted: true, defaultPrevented: false };

// --- Escape -----------------------------------------------------------------

test("Escape with no dialog open ends the tour (unchanged)", () => {
  assert.equal(escapeEndsTour(ESC, false), true);
});

test("Escape on an open popup closes only the popup — the tour's listener runs first and sees it open", () => {
  // `window` capture runs before Radix's `document` capture: dialog still open.
  assert.equal(escapeEndsTour(ESC, true), false);
});

test("the regression: Escape after Radix already closed the popup does not end the tour", () => {
  // The order that broke step 5: Radix's capture listener ran first, called
  // preventDefault() and closed the popup, so the dialog now reads closed.
  assert.equal(escapeEndsTour({ ...ESC, defaultPrevented: true }, false), false);
});

test("synthetic or other keys never end the tour", () => {
  assert.equal(escapeEndsTour({ ...ESC, isTrusted: false }, false), false);
  assert.equal(escapeEndsTour({ ...ESC, key: "Enter" }, false), false);
  assert.equal(escapeEndsTour({ ...ESC, key: "Esc" }, false), false);
});

// --- card placement ---------------------------------------------------------

// The coordinator's case: «نقاط القوة والضعف» on a 1152×529 desktop, the merged
// item on full page (a 56rem column — no room for the 20rem card beside it),
// the board scrolled to its top and running past the bottom of the screen.
const VIEWPORT = { width: 1152, height: 529 };
const BOARD = { top: 64, left: 128, width: 896, height: 900 };
const CARD = { width: 320, height: 230 };

test("a tall start-scrolled block keeps its heading clear: the card pins to the bottom", () => {
  const { top } = placeCard(BOARD, CARD, VIEWPORT, false, true);
  assert.equal(top, VIEWPORT.height - CARD.height - MARGIN);
  // The board's heading + tally + legend (its first ~110px) are not covered.
  assert.ok(top >= BOARD.top + 110, `card top ${top}`);
});

test("without the flag the original rule stands (pins to the top here)", () => {
  assert.equal(placeCard(BOARD, CARD, VIEWPORT, false).top, MARGIN);
  assert.equal(placeCard(BOARD, CARD, VIEWPORT, false, false).top, MARGIN);
});

test("the flag changes nothing when the card fits beside, below or above", () => {
  const narrow = { top: 100, left: 600, width: 200, height: 40 };
  assert.deepEqual(
    placeCard(narrow, CARD, VIEWPORT, false, true),
    placeCard(narrow, CARD, VIEWPORT, false, false),
  );
  const short = { top: 40, left: 0, width: 1152, height: 60 };
  assert.deepEqual(
    placeCard(short, CARD, VIEWPORT, true, true),
    placeCard(short, CARD, VIEWPORT, true, false),
  );
});
