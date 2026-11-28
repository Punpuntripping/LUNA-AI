import type {
  AngleMap,
  AngleMapListResponse,
  AttachFromFileRequest,
  FileMatchRequest,
  FileMatchResponse,
  FileRefSectionResponse,
  FilesStatusResponse,
  LibraryFileDetail,
  LibraryFileListResponse,
  WorkspaceItem,
  WorkspaceItemFileRefsResponse,
} from "@contracts";

import { apiFetch } from "./client";

// «الملفات» — the user's file library (backend/app/api/files.py,
// .claude/plans/my_files.md §11) + the two workspace routes the feature needs:
// attach a library file to a conversation, and a report's «من مستنداتك» file
// refs (backend/app/api/workspace.py). Same paths and verbs as the web's
// `filesApi` / `workspaceApi` (frontend/lib/api.ts).
//
// Errors: every `/files*` route answers 404 `FEATURE_OFF` when «الملفات» (or,
// for the angle maps, «الخيوط») is off for this user — the hooks in
// `@/files/use-files` turn that into the switch going off, never an error
// screen. Call these through the hooks unless you need a one-off request.

const enc = encodeURIComponent;

/** Is «الملفات» on for the caller? Always 200 for a signed-in user; reads no
 *  file data. Asked once per session (`useFilesStatus`). */
export function getFilesStatus(): Promise<FilesStatusResponse> {
  return apiFetch<FilesStatusResponse>("/files/status");
}

/** The library: light rows only (never `content_md`), newest first, ≤ 500. */
export function listLibraryFiles(): Promise<LibraryFileListResponse> {
  return apiFetch<LibraryFileListResponse>("/files");
}

/** One file with its full summary, full text and `sections` (or null). */
export function getLibraryFile(itemId: string): Promise<LibraryFileDetail> {
  return apiFetch<LibraryFileDetail>(`/files/${enc(itemId)}`);
}

/** «حذف من الملفات» — stamps `metadata.library_hidden_at`; the conversation's
 *  item is untouched. 204. */
export function hideLibraryFile(itemId: string): Promise<void> {
  return apiFetch<void>(`/files/${enc(itemId)}`, { method: "DELETE" });
}

/** Phase 1b: does this user already have this file (name + size + type)?
 *  Build the body with `fileMatchRequestFor` (contracts). */
export function matchLibraryFile(body: FileMatchRequest): Promise<FileMatchResponse> {
  return apiFetch<FileMatchResponse>("/files/match", { method: "POST", body });
}

/** «الخيوط» (.claude/plans/angle_map_ui.md): the user's fresh angle maps, newest
 *  first, as light rows — of one conversation when `conversationId` is given. */
export function listAngleMaps(conversationId?: string | null): Promise<AngleMapListResponse> {
  return apiFetch<AngleMapListResponse>(
    conversationId ? `/files/angle-maps?conversation_id=${enc(conversationId)}` : "/files/angle-maps",
  );
}

/** One angle map in full; 404 when it is not the user's or no longer fresh. */
export function getAngleMap(mapId: string): Promise<AngleMap> {
  return apiFetch<AngleMap>(`/files/angle-maps/${enc(mapId)}`);
}

/**
 * «الملفات» Phase 3: put one of the user's library files into this
 * conversation. Nothing is uploaded, extracted or summarised again; the
 * returned item rides `attachment_ids` like an upload's. Idempotent per
 * conversation (the file's item already there comes back). `fileId` =
 * `file.file_id ?? file.item_id` (web ComposerPlusMenu). On success the caller
 * invalidates `workspaceKeys.byConversation(conversationId)` (web ChatInput).
 */
export function attachFromFile(conversationId: string, fileId: string): Promise<WorkspaceItem> {
  const body: AttachFromFileRequest = { file_id: fileId };
  return apiFetch<WorkspaceItem>(`/conversations/${enc(conversationId)}/workspace/attachments/from-file`, {
    method: "POST",
    body,
  });
}

/** «من مستنداتك» (aggregator_file_refs.md §4.6): the report's citations of the
 *  user's own file sections — one row per `[F1·S7]` / `[F1]`, in order of first
 *  mention. Never gated or metered (the user's own file). */
export function listFileRefs(itemId: string): Promise<WorkspaceItemFileRefsResponse> {
  return apiFetch<WorkspaceItemFileRefsResponse>(`/workspace/${enc(itemId)}/file-refs`);
}

/** One cited section's text for the popup. 410 = the attachment was deleted on
 *  purpose (`FILE_REF_GONE_AR` «لم يعد هذا الملف متاحًا»). */
export function getFileRefSection(itemId: string, refId: string): Promise<FileRefSectionResponse> {
  return apiFetch<FileRefSectionResponse>(`/workspace/${enc(itemId)}/file-refs/${enc(refId)}/section`);
}
