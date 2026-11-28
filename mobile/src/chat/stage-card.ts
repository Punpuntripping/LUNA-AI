import type { StepStatus } from "@contracts";

// Pure rules of the live stage card (components/chat/StageCard.tsx) shared by
// «بحث عميق» / «بحث شامل» (DeepSearchProgress) and «تجهيز المستندات»
// (FilesProgress) — port of the non-drawing half of the web's
// frontend/components/chat/StageCard.tsx. The caller decides status + fill;
// the card only draws.

/** Bar/timer tick. 250ms reads as continuous motion without churning renders. */
export const TICK_MS = 250;

/** How long each rotating header phrase stays before the next (ms). */
export const PHRASE_ROTATION_MS = 7000;

/** Room kept beside a cell's label for the ✓ a finished stage shows. */
export const CHECK_RESERVE_PX = 18;

/** A cell's inline padding (`px-2.5`), each side. */
export const CELL_PADDING_X = 10;

/** The grid is 6 columns: a cell spans 2 (three per row) or 3 (two per row). */
export const GRID_COLUMNS = 6;

/** Title of the standing note above a long-running card (StageNote). */
export const NOTE_TITLE = "شكرًا لتجربتك ريحان";

/** Second sentence of every note: leaving is safe, the run lives on the server. */
export const NOTE_LEAVE_AR =
  "يمكنك تركه يعمل في الخلفية والانشغال بشيء آخر — ستجد الإجابة بانتظارك هنا.";

export interface StageCell {
  key: string;
  /** Full name — shown whenever it fits; always the screen-reader name. */
  label: string;
  /** One-word fallback, used by EVERY cell once any full name does not fit. */
  short: string;
  /** Grid columns out of 6: 2 = three cells per row, 3 = two per row. */
  span: 2 | 3;
  /** Draw a dashed seam (not a solid divider) before this cell: the two
   *  stages run together (search + evaluation). */
  seamBefore?: boolean;
  status: StepStatus;
  /** 0–100. */
  fill: number;
}

/** The cells laid out on the 6-column grid, one array per row (a row closes
 *  once its spans reach 6, like CSS grid auto-placement for these spans). */
export function stageRows<T extends { span: number }>(cells: readonly T[]): T[][] {
  const rows: T[][] = [];
  let row: T[] = [];
  let used = 0;
  for (const cell of cells) {
    if (used + cell.span > GRID_COLUMNS && row.length > 0) {
      rows.push(row);
      row = [];
      used = 0;
    }
    row.push(cell);
    used += cell.span;
  }
  if (row.length > 0) rows.push(row);
  return rows;
}

/** One cell's measurements: its own width and its hidden full-name probe's. */
export interface CellMeasure {
  cell?: number;
  probe?: number;
}

/**
 * Cells show their full names when every one fits, otherwise ALL cells show one
 * word each (phones) — mixed long and short names read badly. Measured against
 * a hidden full-name copy (bold, like the active cell), so the decision never
 * depends on which label is currently showing — no flip-flop.
 *
 * Returns `null` until every key has both measurements (the caller keeps its
 * last decision meanwhile).
 */
export function tightCells(keys: readonly string[], measures: Readonly<Record<string, CellMeasure>>): boolean | null {
  let tight = false;
  for (const key of keys) {
    const m = measures[key];
    if (m?.cell === undefined || m.probe === undefined) return null;
    const room = m.cell - 2 * CELL_PADDING_X - CHECK_RESERVE_PX;
    if (m.probe > room) tight = true;
  }
  return tight;
}

/**
 * Elapsed wall-clock as mm:ss in Latin digits ("01:50") — the web's
 * `formatElapsedAr` (the app's `formatElapsed` is m:ss). Built by hand rather
 * than through `toLocaleString`. Counts use `formatCount` (src/lib/format.ts),
 * the same rule as the web's `formatCountAr`.
 */
export function formatStageElapsed(ms: number): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}
