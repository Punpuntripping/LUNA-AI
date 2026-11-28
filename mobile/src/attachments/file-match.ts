import type { FileMatch, FileMatchDecision, MatchedUploadStatus } from "@contracts";

import type { UploadStatus } from "./upload-manager";

// #12 — the same-file approval (my_files.md §3.8, D12; web
// hooks/use-file-match-queue.ts + components/files/FileMatchDialog.tsx). The
// app asks `POST /files/match` beside the upload of a picked file and, for a
// copy already in THIS conversation, queues one question per file in ONE
// popup: «استخدام الموجود» / «رفع نسخة جديدة». Nothing changes without
// approval — closing the popup, or sending first, keeps the new upload.
// The decision itself is `planMatchedUpload` (contracts). Pure — tested.

/** One picked file the backend recognised (web `FileMatchDialogItem`). */
export interface FileMatchItem {
  /** The chip id. */
  key: string;
  match: FileMatch;
}

/** The phone chip's state → the contract's upload state. */
export function matchedUploadStatus(status: UploadStatus): MatchedUploadStatus {
  switch (status) {
    case "preparing":
    case "attaching":
      return "queued";
    case "uploading":
    case "finalizing":
      return "uploading";
    case "completed":
      return "completed";
    case "failed":
      return "failed";
  }
}

/**
 * Is this answer worth a question? Only a copy in the SAME conversation (web
 * Phase 1b; the backend's `CROSS_CONVERSATION_MATCH` is off), only while the
 * file still waits in the composer (not removed, not sent), and never a file
 * whose extraction is known to be short («ننصح بإعادة إرفاق هذا الملف») — the
 * backend already leaves those out; this is the belt to its braces.
 */
export function shouldProposeMatch(
  match: FileMatch | null | undefined,
  opts: { stillPending: boolean; reattachAdvised: boolean },
): match is FileMatch {
  if (!match || match.same_conversation !== true || !match.item_id) return false;
  return opts.stillPending && !opts.reattachAdvised;
}

/** A file matched in quick succession joins the open popup (once). */
export function enqueueMatch(queue: readonly FileMatchItem[], item: FileMatchItem): FileMatchItem[] {
  return queue.some((i) => i.key === item.key) ? queue.slice() : [...queue, item];
}

/** A file left the composer: its question leaves the popup. */
export function dropMatch(queue: readonly FileMatchItem[], key: string): FileMatchItem[] {
  return queue.filter((i) => i.key !== key);
}

/** One decision per queued file; anything unanswered keeps its new upload. */
export function decisionsFor(
  items: readonly FileMatchItem[],
  decided: Readonly<Record<string, FileMatchDecision>>,
): { key: string; match: FileMatch; decision: FileMatchDecision }[] {
  return items.map((item) => ({ key: item.key, match: item.match, decision: decided[item.key] ?? "upload_new" }));
}

/** The popup's step, kept inside the list as it grows or shrinks. */
export function clampMatchStep(step: number, total: number): number {
  return Math.min(Math.max(step, 0), Math.max(total - 1, 0));
}

/** The popup header: «ملف موجود ضمن ملفاتك» / «ملفات موجودة ضمن ملفاتك». */
export function fileMatchTitle(total: number): string {
  return total > 1 ? "ملفات موجودة ضمن ملفاتك" : "ملف موجود ضمن ملفاتك";
}
