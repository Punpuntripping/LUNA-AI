import {
  canonicalFileRef,
  FILE_REF_TAG_RE,
  FILE_REFS_AR,
  findFileRefTags,
  formatSectionPages,
  type FileRefRow,
} from "@contracts";

import { typeVariants } from "@/theme/typography";

// «من مستنداتك» view rules — pure (no RN), unit-tested under node. Ported from
// the web's AgentSearchViewer.tsx / FileRefList.tsx / FileRefSectionDialog.tsx
// (aggregator_file_refs.md §4.6); the copy is `FILE_REFS_AR` (@contracts).

/** Non-global twin of FILE_REF_TAG_RE: `.test()` keeps no `lastIndex` between calls. */
const FILE_REF_TAG_ONCE_RE = new RegExp(FILE_REF_TAG_RE.source, "i");

/**
 * Does this report body cite one of the user's files (`[F3·S7]` / `[F2]`)?
 * The backend writes the `/file-refs` rows FROM these tags, so a body without
 * one has none and is never asked (web lib/source-menu.ts `hasFileRefTag`).
 */
export function bodyCitesFiles(body: string | null | undefined): boolean {
  if (!body || !body.includes("[")) return false;
  return FILE_REF_TAG_ONCE_RE.test(body);
}

/** A ref's lookup key: canonical when it parses, else as written. */
export function fileRefKey(ref: string): string {
  return canonicalFileRef(ref) ?? ref;
}

/** Rows by canonical ref — what the body's tags resolve against. */
export function indexFileRefs(rows: readonly FileRefRow[]): Map<string, FileRefRow> {
  return new Map(rows.map((row) => [fileRefKey(row.ref_id), row]));
}

/** The row a tag / list line points at; `null` when the report has none for it. */
export function fileRefRowFor(index: ReadonlyMap<string, FileRefRow>, ref: string | null): FileRefRow | null {
  return ref ? (index.get(fileRefKey(ref)) ?? null) : null;
}

/**
 * The rows «من مستنداتك» lists: all of them, or — a preview-locked report —
 * only the parts its VISIBLE text cites.
 */
export function listedFileRefs(rows: FileRefRow[], locked: boolean, visibleContent: string): FileRefRow[] {
  if (!locked) return rows;
  const shown = new Set(findFileRefTags(visibleContent).flatMap((t) => t.refs));
  return rows.filter((row) => shown.has(fileRefKey(row.ref_id)));
}

/** `null` section = the whole document (the square shows the file icon). */
export function isWholeDocument(row: Pick<FileRefRow, "section_seq">): boolean {
  return row.section_seq == null;
}

/**
 * One «من مستنداتك» line: «أسباب الحكم — الحكم المرفق» + «(ص 3–4)»; a whole
 * document reads as its title.
 */
export function fileRefListLine(row: FileRefRow): { text: string; pages: string } {
  const pages = formatSectionPages(row.page_from, row.page_to);
  if (row.section_seq == null) return { text: row.doc_title || FILE_REFS_AR.wholeDocument, pages };
  const what = row.what || FILE_REFS_AR.sectionLabel(row.section_seq);
  return { text: row.doc_title ? `${what} — ${row.doc_title}` : what, pages };
}

type SheetHeadRow = Pick<
  FileRefRow,
  "section_seq" | "doc_title" | "what" | "page_from" | "page_to" | "owner" | "brought_by"
>;

/** The section sheet's title: the section's description (or «القسم 7»); a whole document its title. */
export function fileRefSheetTitle(head: SheetHeadRow): string {
  if (head.section_seq == null) return head.doc_title || FILE_REFS_AR.wholeDocument;
  return head.what || FILE_REFS_AR.sectionLabel(head.section_seq);
}

/** The muted line under the title, in the web's order: document · «القسم 7» · pages · owner · «قدّمه». */
export function fileRefSheetMeta(head: SheetHeadRow): string[] {
  const whole = head.section_seq == null;
  const out: string[] = [];
  if (!whole && head.doc_title) out.push(head.doc_title);
  out.push(head.section_seq == null ? FILE_REFS_AR.wholeDocument : FILE_REFS_AR.sectionLabel(head.section_seq));
  const pages = formatSectionPages(head.page_from, head.page_to);
  if (pages) out.push(pages);
  if (head.owner) out.push(`${FILE_REFS_AR.owner}: ${head.owner}`);
  if (head.brought_by) out.push(`${FILE_REFS_AR.broughtBy}: ${head.brought_by}`);
  return out;
}

/** A square's border + vertical padding: 1 + 1, top and bottom. */
export const FILE_REF_SQUARE_CHROME = 4;

/**
 * Size and vertical place of the inline chip in a report paragraph.
 *
 * Both platforms sit an inline view's BOTTOM on the text baseline (iOS
 * RCTTextLayoutManager, Android TextLayoutManager `getLineBaseline - height`).
 * `drop` lowers it so its middle lands ¼ em above the baseline — the web's
 * `align-middle` (box middle at baseline + half the x-height) for Naskh body
 * text. `scale` = «إعدادات الخط» size (the body and the number grow together;
 * the reader's line SPACING is the body's, not the number's); `fontScale` = the
 * OS text size, already capped like AppText.
 */
export function fileRefChipMetrics(
  scale: number,
  fontScale: number,
): { lineHeight: number; height: number; drop: number } {
  const lineHeight = Math.round(typeVariants.xs.lineHeight * scale);
  const height = lineHeight * fontScale + FILE_REF_SQUARE_CHROME;
  const bodyFont = typeVariants.base.fontSize * scale * fontScale;
  return { lineHeight, height, drop: Math.max(0, Math.round(height / 2 - bodyFont / 4)) };
}

/** What the sheet's body shows. */
export type FileRefSheetBody = "gone" | "loading" | "error" | "text" | "empty";

/** Web order: a deleted file wins, then loading, a failed read, the text, empty. */
export function fileRefSheetBody(state: { gone: boolean; loading: boolean; error: boolean; text: string }): FileRefSheetBody {
  if (state.gone) return "gone";
  if (state.loading) return "loading";
  if (state.error) return "error";
  return state.text ? "text" : "empty";
}
