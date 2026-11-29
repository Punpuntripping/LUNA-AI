// ScrollSheet's height rule (pure, so `npm test` covers it).
//
// Owner (2026-11-29): a reference or an attachment opened inside a report
// slides up from below and covers between 50% and 70% of the screen — a short
// body sits at 50%, a longer one grows to 70% and scrolls inside it.

/** The panel never covers less than this share of the window… */
export const SCROLL_SHEET_MIN_RATIO = 0.5;
/** …nor more than this one. */
export const SCROLL_SHEET_MAX_RATIO = 0.7;

export interface ScrollSheetMeasures {
  /** Window height (dp). */
  window: number;
  /** The Sheet frame around the layout: its paddings, the grabber and the
   *  bottom safe area (`SHEET_FRAME + insets.bottom`). */
  frame: number;
  /** The pinned title row, as laid out (0 until measured). */
  header: number;
  /** The pinned «تراجع» row, as laid out (0 until measured). */
  footer: number;
  /** The scrolling body's content height (0 until measured). */
  content: number;
}

/** A measured size: finite and positive, else 0. */
function size(n: number): number {
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/**
 * The layout's height INSIDE the Sheet frame: what title + body + «تراجع»
 * need, with the whole panel (frame included) kept within [50%, 70%] of the
 * window. Unmeasured parts count as 0, so the first frame sits at 50% and the
 * sheet grows once the body is laid out. Never shorter than the two pinned
 * rows (a tiny window at a large font scale still shows «×» and «تراجع»).
 */
export function scrollSheetHeight(m: ScrollSheetMeasures): number {
  const window = size(m.window);
  const frame = size(m.frame);
  const pinned = size(m.header) + size(m.footer);
  const min = Math.round(window * SCROLL_SHEET_MIN_RATIO) - frame;
  const max = Math.round(window * SCROLL_SHEET_MAX_RATIO) - frame;
  const need = Math.ceil(pinned + size(m.content));
  return Math.max(pinned, Math.min(max, Math.max(min, need)));
}
