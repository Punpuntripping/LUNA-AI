/**
 * Pure decisions of the coach-mark engine — no React, no DOM — so they are
 * unit-tested (`__tests__/tour-logic.test.ts`). `TourCard` places itself with
 * `placeCard`; `TourOverlay`'s Escape listener asks `escapeEndsTour`.
 */

/** Gap between the anchor and the card. */
export const GAP = 12;
/** Minimum distance from the viewport edge (before safe-area insets). */
export const MARGIN = 12;

export interface CardRect {
  top: number;
  left: number;
  width: number;
  height: number;
}

export interface CardSize {
  width: number;
  height: number;
}

export interface CardPosition {
  top: number;
  left: number;
}

/**
 * Desktop prefers a side placement (the anchor keeps its vertical context);
 * mobile always flips above/below, because there is no horizontal room to
 * speak of at 390px and a side card would cover the target it points at (§7.3).
 *
 * `pinToBottom` — only for the case where the card fits neither above nor
 * below (an anchor taller than the screen): pin to the BOTTOM edge, so the
 * anchor's top — its heading — stays readable. Set for steps that scroll their
 * anchor to its top (`scrollBlock: "start"`, the «البحث الشامل» blocks). Off,
 * the rule is the original one: whichever edge leaves more of the anchor
 * visible.
 */
export function placeCard(
  rect: CardRect,
  size: CardSize,
  viewport: { width: number; height: number },
  isMobile: boolean,
  pinToBottom = false,
): CardPosition {
  const clamp = (value: number, min: number, max: number) =>
    Math.min(Math.max(value, min), Math.max(min, max));

  const anchorRight = rect.left + rect.width;
  const anchorBottom = rect.top + rect.height;

  if (!isMobile) {
    const roomStart = rect.left - GAP - MARGIN;
    const roomEnd = viewport.width - anchorRight - GAP - MARGIN;
    if (roomStart >= size.width || roomEnd >= size.width) {
      const left =
        roomStart >= size.width
          ? rect.left - GAP - size.width
          : anchorRight + GAP;
      const top = clamp(
        rect.top + rect.height / 2 - size.height / 2,
        MARGIN,
        viewport.height - size.height - MARGIN,
      );
      return { top, left };
    }
  }

  const roomBelow = viewport.height - anchorBottom - GAP - MARGIN;
  const roomAbove = rect.top - GAP - MARGIN;
  let top: number;
  if (roomBelow >= size.height) {
    top = anchorBottom + GAP;
  } else if (roomAbove >= size.height) {
    top = rect.top - GAP - size.height;
  } else {
    // Neither side fits (tall anchor on a short viewport). Pin to whichever
    // edge leaves more of the anchor visible rather than covering it dead
    // centre — or to the bottom when the step wants the anchor's top kept
    // clear; the card is capped at 70dvh so it can never fill the screen.
    top =
      pinToBottom || roomBelow >= roomAbove
        ? viewport.height - size.height - MARGIN
        : MARGIN;
  }

  const left = clamp(
    rect.left + rect.width / 2 - size.width / 2,
    MARGIN,
    viewport.width - size.width - MARGIN,
  );
  return { top, left };
}

/**
 * Does this keydown end the tour?
 *
 * Escape belongs to an open dialog first: on a dialog (the reveal dialog, the
 * file-ref popup) it closes THAT, and the step carries on — «البحث الشامل»
 * step 5 then advances, exactly as with the popup's X. With no dialog open,
 * Escape ends the tour, as it always has. Untrusted events never count (the
 * synthetic Escape `dismissSourceDialog` may dispatch).
 *
 * WHY THE ORDER MATTERS. Radix listens for Escape on `document` in the CAPTURE
 * phase, calls `preventDefault()`, and closes the dialog; React flushes that
 * close in the microtask checkpoint between listeners, so a bubble-phase
 * listener already finds the dialog `data-state="closed"` — and used to end
 * the whole tour. Two locks, either one enough:
 *   - `TourOverlay` listens on `window` in the capture phase, i.e. BEFORE
 *     Radix, while the dialog still reads as open (`dialogOpen`);
 *   - an Escape someone already handled (`defaultPrevented` — Radix's mark)
 *     never ends the tour, whichever listener runs first.
 */
export function escapeEndsTour(
  event: { key: string; isTrusted: boolean; defaultPrevented: boolean },
  dialogOpen: boolean,
): boolean {
  if (event.key !== "Escape" || !event.isTrusted) return false;
  if (event.defaultPrevented) return false;
  return !dialogOpen;
}
