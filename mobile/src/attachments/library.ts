import { fileTypePillLabel, searchLibraryFiles, type LibraryFile } from "@contracts";

import { MAX_ATTACHMENTS, MSG_TOO_MANY } from "./limits";

// #11 — «+» → «من الملفات» (my_files.md §3.5, Phase 3; web ComposerPlusMenu
// MyFilesMenuList + ChatInput queueLibraryFiles / attachLibraryFiles). A picked
// library file becomes an ordinary attachment chip whose item comes from
// `POST …/workspace/attachments/from-file` instead of an upload: no bytes, no
// OCR pages, no new summary. Pure — `npm test` covers it.

/** One file picked in the «من الملفات» list (web `LibraryFilePick`, frontend/types). */
export interface LibraryFilePick {
  /** `user_files.file_id` (or one of its conversation items' ids). */
  fileId: string;
  title: string;
  filename: string | null;
  mimeType: string | null;
}

// Web ChatInput.tsx:940 / :980, verbatim.
export const MSG_ATTACH_FAILED = "تعذّر إرفاق الملف";
export const MSG_LIBRARY_NEEDS_CONVERSATION = "ابدأ محادثة أولاً قبل إرفاق الملفات";

/** The list shows its search box only above this many files (web `files.length > 6`). */
export const LIBRARY_SEARCH_FROM = 7;

/** A row of `GET /files` → the pick (web: `file.file_id ?? file.item_id`). */
export function libraryFilePick(file: LibraryFile): LibraryFilePick {
  return {
    fileId: file.file_id ?? file.item_id,
    title: file.title,
    filename: file.filename,
    mimeType: file.mime_type,
  };
}

/** The list row's label (web MyFilesMenuList). */
export function libraryFileLabel(file: Pick<LibraryFile, "title" | "filename">): string {
  return file.title.trim() || file.filename || "ملف";
}

/** The row's trailing type word, or null («أخرى» / untyped show none). */
export function libraryFileTypeLabel(file: Pick<LibraryFile, "doc_type">): string | null {
  return fileTypePillLabel(file.doc_type);
}

/** What the list shows for a typed filter (an empty query = everything, newest first). */
export function filterLibraryFiles<T extends LibraryFile>(files: readonly T[], query: string): T[] {
  return query.trim() ? searchLibraryFiles(files, query) : files.slice();
}

/** The chip's names (web attachLibraryFiles): `name` carries the extension,
 *  `displayName` is what the card shows. */
export function libraryChipNames(pick: LibraryFilePick): { name: string; displayName: string } {
  const name = (pick.filename ?? "").trim() || pick.title.trim() || "ملف";
  return { name, displayName: pick.title.trim() || name };
}

/** The title the server gave the new item, else the pick's (web `.then`). */
export function attachedDisplayName(rowTitle: string | null | undefined, pick: LibraryFilePick): string {
  return (rowTitle ?? "").trim() || libraryChipNames(pick).displayName;
}

export type LibraryQueuePlan =
  | { kind: "nothing" }
  | { kind: "error"; error: string }
  | { kind: "attach"; picks: LibraryFilePick[] };

/**
 * Web queueLibraryFiles: drop picks already held by a chip (same file), then
 * share MAX_ATTACHMENTS with every other chip — over it, the whole pick is
 * refused with the composer's «الحد الأقصى 5 ملفات».
 */
export function planLibraryPicks(
  chips: readonly { libraryFileId: string | null }[],
  picks: readonly LibraryFilePick[],
  max: number = MAX_ATTACHMENTS,
): LibraryQueuePlan {
  const held = new Set(chips.flatMap((c) => (c.libraryFileId ? [c.libraryFileId] : [])));
  const fresh: LibraryFilePick[] = [];
  for (const p of picks) {
    if (held.has(p.fileId)) continue;
    held.add(p.fileId);
    fresh.push(p);
  }
  if (fresh.length === 0) return { kind: "nothing" };
  if (chips.length + fresh.length > max) return { kind: "error", error: MSG_TOO_MANY };
  return { kind: "attach", picks: fresh };
}
