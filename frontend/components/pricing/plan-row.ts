/**
 * The card row under /pricing's and the landing teaser's «أسبوعي | شهري | سنوي»
 * toggle, by card count. Owner 2026-11-21: cards always side by side, never
 * 2×2 — one swipeable row below lg (each card 17–19rem, snap), all across from
 * lg. pt-4 keeps the «الأكثر شيوعاً» badge inside the scroller.
 *
 * - 4+ (the old monthly row with basic): four across in the full rail.
 * - 3 (monthly pro / pro_plus / max, and yearly): three across in a narrower
 *   rail, so each card keeps the four-across width.
 * - 1–2 («أسبوعي» = basic alone): centred at the same card width.
 *
 * Literal class strings only — Tailwind scans this file.
 */
export function planRowClass(count: number): string {
  if (count >= 4) {
    return "-mx-4 px-4 lg:mx-0 lg:px-0 flex snap-x snap-mandatory gap-4 overflow-x-auto pb-3 pt-4 [&>*]:w-[17rem] [&>*]:shrink-0 [&>*]:snap-start sm:[&>*]:w-[19rem] lg:grid lg:grid-cols-4 lg:overflow-visible lg:pb-0 lg:pt-0 lg:[&>*]:w-auto";
  }
  if (count === 3) {
    return "-mx-4 px-4 lg:mx-auto lg:max-w-4xl lg:px-0 flex snap-x snap-mandatory gap-4 overflow-x-auto pb-3 pt-4 [&>*]:w-[17rem] [&>*]:shrink-0 [&>*]:snap-start sm:[&>*]:w-[19rem] lg:grid lg:grid-cols-3 lg:overflow-visible lg:pb-0 lg:pt-0 lg:[&>*]:w-auto";
  }
  return "flex justify-center gap-4 pt-4 [&>*]:w-full [&>*]:max-w-[19rem]";
}
