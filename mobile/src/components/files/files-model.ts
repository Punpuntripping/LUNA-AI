import {
  formatFileCount,
  stripMarkdownImages,
  type FileListLayout,
  type FilePinnedText,
  type FileSection,
  type FileTypeChip,
  type FileTypeFilter,
  type LibraryFile,
  type SectionOwnerGroup,
  type SectionRun,
  type WorkspaceItem,
} from "@contracts";

import { chunkMarkdown } from "@/components/source/chunk-markdown";
import { FILES_COPY, FILES_INLINE_COPY } from "@/files/copy";

// Pure rules of the «الملفات» screens (web components/files/FilesPage,
// FileDocCard, FileSections, FileViewer, PaneFileList; WorkspacePane's tab
// split). No React Native here so `npm test` covers it. The wire helpers
// (arranging, search, labels, owners) are in `@contracts` (files.ts).

// --- /files (web FilesPage) ---------------------------------------------------

/** What an untyped file is, when the summarizer has not said: its format
 *  (web FileDocCard `formatLabel`). */
export function fileFormatLabel(mime: string | null | undefined): string | null {
  if (!mime) return null;
  if (mime === "application/pdf") return "PDF";
  if (mime.startsWith("image/")) return FILES_INLINE_COPY.imageFormat;
  return null;
}

/** A chip whose last file was just removed falls back to «الكل». */
export function activeTypeFilter(filter: FileTypeFilter, chips: readonly FileTypeChip[]): FileTypeFilter {
  return filter === "all" || chips.some((c) => c.type === filter) ? filter : "all";
}

/** The page subtitle: «120 ملفًا من محادثاتك», or the empty line before the
 *  first file. The count is the larger of `total` and the rows in hand. */
export function librarySubtitle(fileCount: number, total: number | undefined): string {
  if (fileCount <= 0) return FILES_COPY.pageSubtitleEmpty;
  return `${formatFileCount(Math.max(total ?? 0, fileCount))} ${FILES_COPY.pageSubtitleSuffix}`;
}

/** One row of the /files list: a type heading (grouped layout) or a card. */
export type LibraryRow =
  | { type: "group"; key: string; label: string; count: number; first: boolean }
  | { type: "card"; key: string; file: LibraryFile };

/** `arrangeLibraryFiles` → list rows: one grid on a phone (1 column), the
 *  grouped layout as heading + cards per type. */
export function libraryRows(layout: FileListLayout<LibraryFile>): LibraryRow[] {
  if (layout.kind === "flat") {
    return layout.files.map((file) => ({ type: "card", key: file.item_id, file }));
  }
  const rows: LibraryRow[] = [];
  layout.groups.forEach((group, i) => {
    rows.push({ type: "group", key: `g-${group.type}`, label: group.label, count: group.files.length, first: i === 0 });
    for (const file of group.files) rows.push({ type: "card", key: file.item_id, file });
  });
  return rows;
}

// --- pane «المخرجات» (web WorkspacePane) ----------------------------------------

export type PaneTab = "items" | "files";

export interface PaneSplit {
  /** «العناصر»: every non-attachment kind (and not the pinned-texts card when
   *  it lives under «الملفات»). */
  otherItems: WorkspaceItem[];
  /** «الملفات»: the attachments. */
  fileItems: WorkspaceItem[];
  /** The «النصوص المثبّتة» card listed above the files (`FILE_PINNED_TEXTS_UI_*`). */
  pinnedItems: WorkspaceItem[];
}

/** The pane's two tabs over one list (web WorkspacePane `otherItems /
 *  fileItems / pinnedItems`). Server order is kept. */
export function paneSplit(items: readonly WorkspaceItem[], pinnedInFiles: boolean): PaneSplit {
  const pinnedHere = (i: WorkspaceItem) => pinnedInFiles && i.kind === "pinned_texts";
  return {
    otherItems: items.filter((i) => i.kind !== "attachment" && !pinnedHere(i)),
    fileItems: items.filter((i) => i.kind === "attachment"),
    pinnedItems: items.filter(pinnedHere),
  };
}

/** «العناصر (n)» / «الملفات (n)» — the tab's accessible name (the count is a
 *  separate muted label on screen, as on the web). */
export function tabA11yLabel(label: string, count: number | undefined): string {
  return count === undefined ? label : `${label} (${count})`;
}

/**
 * The pane's «الخيوط» stack from the per-map queries, in list order (web
 * PaneFilesTab): a map still loading is `null` (a placeholder), a map that no
 * longer opens is left out; `allFailed` = every one failed.
 */
export function stackedAngleMaps<T>(details: readonly { isError: boolean; data?: T | undefined }[]): {
  maps: (T | null)[];
  allFailed: boolean;
} {
  return {
    maps: details.flatMap((q) => (q.isError ? [] : [q.data ?? null])),
    allFailed: details.length > 0 && details.every((q) => q.isError),
  };
}

// --- an opened file (web FileViewer / FileSections) ----------------------------

/** A section's row title: its `what`, else «القسم n» (web SectionRow). */
export function sectionTitle(section: Pick<FileSection, "what" | "seq">): string {
  return section.what.trim() || `القسم ${section.seq}`;
}

/** The active owner filter: a key no longer among the groups reads as «الكل». */
export function activeOwnerKey(ownerKey: string | null, groups: readonly SectionOwnerGroup[]): string | null {
  return ownerKey && groups.some((g) => g.key === ownerKey) ? ownerKey : null;
}

/** Every shown section is open (the «طيّ الكل» state). */
export function allSectionsExpanded(visible: readonly Pick<FileSection, "seq">[], expanded: ReadonlySet<number>): boolean {
  return visible.length > 0 && visible.every((s) => expanded.has(s.seq));
}

/** «توسيع الكل» / «طيّ الكل»: all open → none; otherwise every shown section. */
export function toggleAllSections(
  visible: readonly Pick<FileSection, "seq">[],
  expanded: ReadonlySet<number>,
): ReadonlySet<number> {
  return allSectionsExpanded(visible, expanded) ? new Set() : new Set(visible.map((s) => s.seq));
}

/** One section opened or closed. */
export function toggleSection(expanded: ReadonlySet<number>, seq: number): ReadonlySet<number> {
  const next = new Set(expanded);
  if (next.has(seq)) next.delete(seq);
  else next.add(seq);
  return next;
}

/**
 * A stored text as render blocks: OCR image placeholders (`![img-0.jpeg](…)`)
 * dropped — they point at nothing — then cut on blank lines so a 31,886-char
 * section or a whole file renders block by block in a virtualised list. `[]`
 * when nothing is left to show.
 */
export function textBlocks(text: string | null | undefined): string[] {
  const shown = stripMarkdownImages(text ?? "").trim();
  return shown ? chunkMarkdown(shown) : [];
}

/**
 * The outline as list rows (one FlashList for the whole file — the web renders
 * a closed row with no text, and an «توسيع الكل» row's text only near the
 * screen; a virtualised list gives the same). Per document run: an optional
 * heading, then one boxed list — a header row per section and, for an open
 * one, its text blocks (or «لا يحتوي هذا القسم على نص») and its «الإحالات».
 *
 * Box flags: `boxStart` = first row of a run's box (top border + corners),
 * `boxEnd` = last one (bottom border + corners), `runGap` = the space between
 * runs (web `space-y-4`); a body's `bodyStart` / `bodyEnd` pad the open panel.
 */
export type SectionListRow =
  | { type: "doc"; key: string; heading: string; runGap: boolean }
  | {
      type: "head";
      key: string;
      section: FileSection;
      expanded: boolean;
      boxStart: boolean;
      boxEnd: boolean;
      runGap: boolean;
    }
  | { type: "body"; key: string; text: string | null; bodyStart: boolean; bodyEnd: boolean; boxEnd: boolean }
  | { type: "pins"; key: string; pins: FilePinnedText[]; bodyStart: boolean; boxEnd: boolean };

export function sectionListRows(
  runs: readonly SectionRun<FileSection>[],
  expanded: ReadonlySet<number>,
): SectionListRow[] {
  const rows: SectionListRow[] = [];
  runs.forEach((run, runIndex) => {
    const runKey = `${run.documentIndex ?? "x"}-${runIndex}`;
    const gap = runIndex > 0;
    if (run.heading) rows.push({ type: "doc", key: `doc-${runKey}`, heading: run.heading, runGap: gap });
    run.sections.forEach((section, i) => {
      const isOpen = expanded.has(section.seq);
      const lastInRun = i === run.sections.length - 1;
      rows.push({
        type: "head",
        key: `h-${runKey}-${section.seq}`,
        section,
        expanded: isOpen,
        boxStart: i === 0,
        boxEnd: lastInRun && !isOpen,
        runGap: i === 0 && gap && !run.heading,
      });
      if (!isOpen) return;
      const blocks = textBlocks(section.content_md);
      const pins = section.pinned_texts && section.pinned_texts.length > 0 ? section.pinned_texts : null;
      const bodies: (string | null)[] = blocks.length > 0 ? blocks : [null];
      bodies.forEach((text, b) => {
        const lastBody = b === bodies.length - 1 && !pins;
        rows.push({
          type: "body",
          key: `b-${runKey}-${section.seq}-${b}`,
          text,
          bodyStart: b === 0,
          bodyEnd: lastBody,
          boxEnd: lastBody && lastInRun,
        });
      });
      if (pins) {
        rows.push({ type: "pins", key: `p-${runKey}-${section.seq}`, pins, bodyStart: false, boxEnd: lastInRun });
      }
    });
  });
  return rows;
}
