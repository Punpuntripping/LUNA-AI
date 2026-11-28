import {
  ANGLE_KINDS,
  angleDocumentLabel,
  formatAngleCount,
  formatFileCount,
  formatFileDate,
  type AngleClientConfidence,
  type AngleGapKind,
  type AngleKind,
  type AngleMap,
  type AngleMapRow,
  type AngleMapSection,
  type AngleMapSummary,
  type AngleSectionRef,
} from "@contracts";

import { ANGLES_COPY } from "@/files/copy";

// Pure rules behind the «الخيوط» screens — no React / RN, so `npm test` covers
// them. Ports of the logic inlined in the web's components/files/angles/*
// (AnglesViews, AngleMapDiagram, AngleCard, AngleMapView, AngleSectionDialog,
// PaneFilesTab). The wire helpers (`angleMapRows`, `groupAngleMapsByConversation`,
// labels…) stay in `@contracts/angles.ts`.

/** «الخيوط» | «الملفات» — the switch at the front of «الملفات». */
export type FilesView = "angles" | "files";

/** The switch opens on «الملفات» (owner 2026-11-24), «الخيوط» listed first. */
export const DEFAULT_FILES_VIEW: FilesView = "files";

// --- The map (AngleMapDiagram) ----------------------------------------------

/** px; below this the documents scroll sideways. */
export const MIN_COLUMN = 84;
/** Section numbers shown per cell; the rest are «+n» (tap → the angle's card lists them all). */
export const CELL_MAX = 6;

export interface DiagramLayout {
  /** One document (or none): no document header, no line along the rows. */
  single: boolean;
  labelWidth: number;
  columnWidth: number;
  /** The grid's full width (label column + every document column). */
  width: number;
  /** Wider than the space it has → it scrolls sideways, with the hint above. */
  overflowing: boolean;
}

/**
 * The web's widths, from the space the map has (`available`, the scroller's
 * inner width; 0 = not measured yet): a narrower label column under 420 px,
 * the documents sharing the rest, never under `MIN_COLUMN` each.
 */
export function diagramLayout(available: number, documentCount: number): DiagramLayout {
  const single = documentCount <= 1;
  const labelWidth = available > 0 && available < 420 ? 118 : 156;
  const columnWidth = single
    ? Math.max(available - labelWidth, MIN_COLUMN)
    : Math.max(MIN_COLUMN, Math.floor((Math.max(available, 1) - labelWidth) / documentCount));
  const width = labelWidth + columnWidth * Math.max(documentCount, 1);
  const overflowing = available > 0 && width > available + 1;
  return { single, labelWidth, columnWidth, width, overflowing };
}

/**
 * The straight line along a row, from the middle of the first document column
 * it reaches to the middle of the last (offset from the row's start edge).
 * null when the map has one document or the angle reaches a single column.
 */
export function rowLine(
  row: Pick<AngleMapRow, "first" | "last">,
  layout: Pick<DiagramLayout, "single" | "labelWidth" | "columnWidth">,
): { start: number; width: number } | null {
  const { first, last } = row;
  if (layout.single || first == null || last == null || last <= first) return null;
  return {
    start: layout.labelWidth + first * layout.columnWidth + layout.columnWidth / 2,
    width: (last - first) * layout.columnWidth,
  };
}

/** A cell's numbers: all of them, or the first `CELL_MAX` and «+n» for the rest
 *  (never «+1» — a seventh number is shown instead). */
export function cellChips<T>(sections: readonly T[]): { shown: readonly T[]; more: number } {
  if (sections.length > CELL_MAX + 1) {
    return { shown: sections.slice(0, CELL_MAX), more: sections.length - CELL_MAX };
  }
  return { shown: sections, more: 0 };
}

// --- Cards and gaps (AngleCard / AngleMapView) --------------------------------

/** Sections listed before «عرض الكل». */
export const SECTIONS_SHOWN = 5;

/** The refs of an angle or a gap that name a section the map carries (a flaky
 *  run can leave dangling ones), in the model's order. */
export function knownSectionRefs(map: Pick<AngleMap, "sections">, refs: readonly AngleSectionRef[]): AngleSectionRef[] {
  return refs.filter((r) => map.sections.some((s) => s.ref === r.ref));
}

/** The rows a section list shows, and whether it has the «عرض الكل» toggle. */
export function sectionListRows<T>(known: readonly T[], all: boolean): { shown: readonly T[]; toggle: boolean } {
  return {
    shown: all ? known : known.slice(0, SECTIONS_SHOWN),
    toggle: known.length > SECTIONS_SHOWN,
  };
}

/** «المستند 2 · القسم 7» (or «القسم 7» when the map has one document). */
export function sectionRowLabel(section: Pick<AngleMapSection, "document" | "seq">, multiDocument: boolean): string {
  return `${multiDocument ? `${angleDocumentLabel(section.document)} · ` : ""}${ANGLES_COPY.sectionLabel(section.seq)}`;
}

/** The client box's confidence: anything but «واضح» / «مرجّح» reads «غير واضح». */
export function clientConfidence(confidence: unknown): AngleClientConfidence {
  return confidence === "clear" || confidence === "likely" ? confidence : "unclear";
}

/**
 * «صفته في المستندات الأخرى»: the client's name in the map's other documents —
 * only on a map of 2+ documents, only for documents the map has.
 */
export function clientOtherDocuments(
  map: Pick<AngleMap, "client" | "documents">,
): { document: number; text: string }[] {
  if (map.documents.length <= 1) return [];
  return map.client.by_document
    .filter((d) => map.documents.some((doc) => doc.index === d.document))
    .map((d) => ({ document: d.document, text: `${angleDocumentLabel(d.document)}: ${d.party}` }));
}

/** A gap's kind: anything unknown reads «ناقص». */
export function gapKind(kind: unknown): AngleGapKind {
  return kind === "contradiction" || kind === "unanswered" ? kind : "missing";
}

// --- Headings and lists (AnglesViews) ----------------------------------------

/** «رسالة أمس · ملفان · 8 خيوط» — a map's one-line heading. */
export function angleMapHeadingText(
  map: Pick<AngleMap, "created_at" | "documents">,
  angleCount: number,
  now: Date = new Date(),
): string {
  return [ANGLES_COPY.message(formatFileDate(map.created_at, now)), formatFileCount(map.documents.length), formatAngleCount(angleCount)]
    .filter(Boolean)
    .join(" · ");
}

/** The list row's second line: the map's document titles. */
export function documentTitlesLine(map: Pick<AngleMapSummary, "documents">): string {
  return map.documents
    .map((d) => d.title)
    .filter(Boolean)
    .join(" · ");
}

/** The kinds a list row counts — only those with at least one angle, in kind order. */
export function kindCountsShown(kinds: Partial<Record<AngleKind, number>>): { kind: AngleKind; count: number }[] {
  return ANGLE_KINDS.flatMap((kind) => {
    const count = kinds[kind] ?? 0;
    return count > 0 ? [{ kind, count }] : [];
  });
}

/**
 * The pane's stack from the per-map queries (list order): a map still loading
 * is `null` (a placeholder), a map that no longer opens is left out;
 * `allFailed` = every one failed (the stack says «تعذّر تحميل الخيوط»).
 */
export function stackedMaps<T>(details: readonly { isError: boolean; data?: T | undefined }[]): {
  maps: (T | null)[];
  allFailed: boolean;
} {
  return {
    maps: details.flatMap((q) => (q.isError ? [] : [q.data ?? null])),
    allFailed: details.length > 0 && details.every((q) => q.isError),
  };
}

// --- Scrolling to a card / back to the map ------------------------------------

/** Space kept above a card or the map it scrolls to (the web's `scroll-mt-4`). */
export const REVEAL_MARGIN = 16;

/**
 * Where to scroll so a node whose top is `targetY` (content coordinates) sits
 * `margin` below the top of the viewport. `onlyIfAbove`: only when the node's
 * top is above the viewport now (the web's «على الخريطة»: back to the map only
 * once it scrolled away); null = leave the scroll where it is.
 */
export function revealOffset(
  targetY: number,
  currentOffset: number,
  margin: number = REVEAL_MARGIN,
  onlyIfAbove: boolean = false,
): number | null {
  if (!Number.isFinite(targetY)) return null;
  if (onlyIfAbove && targetY >= currentOffset) return null;
  return Math.max(0, targetY - margin);
}
