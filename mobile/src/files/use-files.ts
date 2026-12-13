import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import {
  orderFileRefs,
  type FileMatchRequest,
  type FileRefRow,
  type FileRefSectionResponse,
  type FilesStatusResponse,
  type LibraryFileListResponse,
  type WorkspaceItemFileRefsResponse,
} from "@contracts";

import {
  getAngleMap,
  getFileRefSection,
  getFilesStatus,
  getLibraryFile,
  hideLibraryFile,
  listAngleMaps,
  listFileRefs,
  listLibraryFiles,
  matchLibraryFile,
} from "@/api/files";
import { useSession } from "@/auth/session-store";

import { fileKeys, workspaceItemFileRefKeys } from "./keys";
import {
  FILES_STATUS_OFF,
  isFeatureOffError,
  noRetryOn,
  readFilesStatus,
  statusAfterAngleMapsOff,
  statusAfterFilesOff,
  type FilesStatus,
} from "./status";

export { fileKeys, workspaceItemFileRefKeys } from "./keys";
export { isFileRefGone, type FilesStatus } from "./status";

// «الملفات» server state — port of the web's hooks/use-files.ts and
// hooks/use-workspace-item-file-refs.ts: same endpoints, same query keys, same
// FEATURE_OFF / 404 rules. The app has no build flag: the backend's
// `MY_FILES_USERS` / `ANGLE_MAP_UI_*` / `FILE_PINNED_TEXTS_UI_*` decide, read
// through `GET /files/status`. Every user-visible part of the feature keys off
// `useFilesStatus()` — nothing shows until it says `enabled: true`.
//
//   useFilesStatus()                 → { enabled, settled, angleMaps, pinnedTexts }
//   useFilesEnabled()                → boolean
//   useLibraryFiles({ enabled? })    → GET /files            (FEATURE_OFF → «الملفات» off)
//   useLibraryFile(itemId?)          → GET /files/{id}       (FEATURE_OFF → «الملفات» off)
//   useHideLibraryFile()             → DELETE /files/{id}    (optimistic list removal)
//   useFileMatch()                   → POST /files/match     (mutation)
//   useAngleMapList(conversationId?) → GET /files/angle-maps (FEATURE_OFF → «الخيوط» off)
//   useAngleMap(mapId?)              → GET /files/angle-maps/{id}
//   useAngleMaps(mapIds)             → several maps in full (the pane stacks them)
//   useWorkspaceItemFileRefs(itemId?)→ GET /workspace/{id}/file-refs (never gated)
//   useWorkspaceItemsFileRefs(ids)   → the same, for several reports (same cache)
//   useFileRefSection(itemId?, ref)  → GET /workspace/{id}/file-refs/{ref}/section
// Plain calls (attachFromFile…) live in `@/api/files`.

/**
 * Is «الملفات» on for THIS user? `GET /files/status` once per session per
 * account: never stale, no refetch on foreground / reconnect / mount, one
 * retry at most. Loading, an error, or a signed-out caller all read OFF.
 */
export function useFilesStatus(): FilesStatus {
  const userId = useSession((s) => s.user?.user_id ?? null);
  const query = useQuery({
    queryKey: fileKeys.status(userId),
    queryFn: getFilesStatus,
    enabled: userId !== null,
    staleTime: Infinity,
    gcTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchOnMount: false,
    retry: 1,
  });
  if (userId === null) return FILES_STATUS_OFF;
  return readFilesStatus(query.data, query.isSuccess || query.isError);
}

/** `useFilesStatus().enabled` — the one switch for every visible part. */
export function useFilesEnabled(): boolean {
  return useFilesStatus().enabled;
}

/**
 * The backend can turn the feature off for a user while the app is open. Every
 * `/files` call then answers FEATURE_OFF; on the first one the cached status
 * flips to off, so the sidebar row, the page and the pane tabs leave at once
 * instead of showing an error with a retry that can never work.
 * `scope: "angle_maps"` turns «الخيوط» off alone, never all of «الملفات».
 */
function useFeatureOffGuard(scope: "files" | "angle_maps") {
  const qc = useQueryClient();
  const userId = useSession((s) => s.user?.user_id ?? null);
  return useCallback(
    async <T,>(call: () => Promise<T>): Promise<T> => {
      try {
        return await call();
      } catch (err) {
        if (isFeatureOffError(err)) {
          qc.setQueryData<FilesStatusResponse>(fileKeys.status(userId), (prev) =>
            scope === "files" ? statusAfterFilesOff() : statusAfterAngleMapsOff(prev),
          );
        }
        throw err;
      }
    },
    [qc, userId, scope],
  );
}

/** The library — one response (≤ 500 light rows); type filter and search run on
 *  the client over it (`arrangeLibraryFiles`, `searchLibraryFiles`,
 *  `filterFilesByType` in contracts). Pass `enabled: status.enabled`. */
export function useLibraryFiles(options: { enabled?: boolean } = {}) {
  const guard = useFeatureOffGuard("files");
  return useQuery({
    queryKey: fileKeys.list(),
    queryFn: () => guard(listLibraryFiles),
    enabled: options.enabled ?? true,
  });
}

/** Everything the opened file needs; also what the pane's file viewer reads. */
export function useLibraryFile(itemId: string | undefined) {
  const guard = useFeatureOffGuard("files");
  return useQuery({
    queryKey: fileKeys.detail(itemId ?? ""),
    queryFn: () => guard(() => getLibraryFile(itemId as string)),
    enabled: !!itemId,
  });
}

/**
 * «حذف من الملفات». The card leaves the list at once (optimistic) and comes back
 * if the request fails; the list is refetched either way. The detail cache is
 * dropped — the conversation that used the file keeps it.
 */
export function useHideLibraryFile() {
  const qc = useQueryClient();
  const guard = useFeatureOffGuard("files");
  return useMutation({
    mutationFn: (itemId: string) => guard(() => hideLibraryFile(itemId)),
    onMutate: async (itemId) => {
      await qc.cancelQueries({ queryKey: fileKeys.list() });
      const prev = qc.getQueryData<LibraryFileListResponse>(fileKeys.list());
      if (prev) {
        const files = prev.files.filter((f) => f.item_id !== itemId);
        qc.setQueryData<LibraryFileListResponse>(fileKeys.list(), {
          ...prev,
          files,
          total: Math.max(0, prev.total - (prev.files.length - files.length)),
        });
      }
      return { prev };
    },
    onError: (_err, _itemId, ctx) => {
      if (ctx?.prev) qc.setQueryData(fileKeys.list(), ctx.prev);
    },
    onSuccess: (_data, itemId) => {
      qc.removeQueries({ queryKey: fileKeys.detail(itemId) });
    },
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: fileKeys.list() });
    },
  });
}

/** Phase 1b — asked the moment a file is picked (body: `fileMatchRequestFor`).
 *  Not guarded, like the web: a failed match just means "no match". */
export function useFileMatch() {
  return useMutation({
    mutationFn: (body: FileMatchRequest) => matchLibraryFile(body),
  });
}

/**
 * «الخيوط»: the user's angle maps as light rows, newest first — one
 * conversation's when `conversationId` is given (the pane), all of them
 * otherwise (/files). Asked only while «الخيوط» is on (and `enabled`, default
 * true — the «افتح المصادر» list asks only once an answer cites a file); off
 * or still loading reads as no maps (`data` undefined).
 */
export function useAngleMapList(conversationId?: string | null, options: { enabled?: boolean } = {}) {
  const { angleMaps } = useFilesStatus();
  const guard = useFeatureOffGuard("angle_maps");
  return useQuery({
    queryKey: fileKeys.angleMapList(conversationId),
    queryFn: () => guard(() => listAngleMaps(conversationId)),
    enabled: angleMaps && (options.enabled ?? true),
    staleTime: 60_000,
    retry: 1,
  });
}

/** One angle map in full (`/files/angles/<id>`). */
export function useAngleMap(mapId: string | undefined) {
  const { angleMaps } = useFilesStatus();
  const guard = useFeatureOffGuard("angle_maps");
  return useQuery({
    queryKey: fileKeys.angleMap(mapId ?? ""),
    queryFn: () => guard(() => getAngleMap(mapId as string)),
    enabled: angleMaps && !!mapId,
    staleTime: 60_000,
    retry: 1,
  });
}

/** Several angle maps in full (the pane stacks a conversation's maps) — one
 *  result per id, in order; same cache entries as `useAngleMap`. */
export function useAngleMaps(mapIds: readonly string[]) {
  const { angleMaps } = useFilesStatus();
  const guard = useFeatureOffGuard("angle_maps");
  return useQueries({
    queries: mapIds.map((mapId) => ({
      queryKey: fileKeys.angleMap(mapId),
      queryFn: () => guard(() => getAngleMap(mapId)),
      enabled: angleMaps,
      staleTime: 60_000,
      retry: 1,
    })),
  });
}

/** Stable (module-level), so `select` / `combine` re-run only on new data. */
const selectFileRefs = (data: WorkspaceItemFileRefsResponse): FileRefRow[] => orderFileRefs(data.file_refs ?? []);
const combineFileRefs = (results: { data: FileRefRow[] | undefined; isPending: boolean }[]): ItemsFileRefs => ({
  rowsPerItem: results.map((r) => r.data),
  pending: results.some((r) => r.isPending),
});

export interface ItemsFileRefs {
  /** One entry per id, in order: its rows in `position` order, or `undefined`
   *  while loading / on error (a 403 / 404 is final). */
  rowsPerItem: (FileRefRow[] | undefined)[];
  /** Some request has not answered yet. */
  pending: boolean;
}

/** One report's file refs — shared by the single and the several-at-once hook
 *  (same key, same rules, so they read one cache entry). */
function fileRefsQuery(itemId: string) {
  return {
    queryKey: workspaceItemFileRefKeys.byItem(itemId),
    queryFn: () => listFileRefs(itemId),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnMount: false,
    retry: noRetryOn([403, 404]),
    select: selectFileRefs,
  } as const;
}

/**
 * «من مستنداتك» (aggregator_file_refs.md §4.6): the file refs of one
 * `agent_search` report, in `position` order (`orderFileRefs`); `data`
 * undefined while loading or on error. Written once at publish, never edited:
 * `staleTime: Infinity`, no refetch on foreground / mount. Never gated (the
 * user's own file). A 403/404 (not the caller's item, or an older backend
 * without the route) is an answer — no retries.
 */
export function useWorkspaceItemFileRefs(itemId: string | undefined) {
  return useQuery<WorkspaceItemFileRefsResponse, Error, FileRefRow[]>({
    ...fileRefsQuery(itemId ?? ""),
    enabled: !!itemId,
  });
}

/**
 * The file refs of several reports at once — the «افتح …» button's «من
 * مستنداتك» group (sources_button_outputs.md §1; web
 * hooks/use-workspace-item-file-refs.ts, same name). The same cache entries as
 * `useWorkspaceItemFileRefs` (the report's own «من مستنداتك» and the button
 * share one request), and the same no-refetch rules. Structurally shared: a
 * stable value until a result changes.
 */
export function useWorkspaceItemsFileRefs(itemIds: readonly string[]): ItemsFileRefs {
  return useQueries({
    queries: itemIds.map((itemId) => fileRefsQuery(itemId)),
    combine: combineFileRefs,
  });
}

/** One cited section's text, fetched when the sheet opens (`ref` set). A 410
 *  (`isFileRefGone` → `FILE_REF_GONE_AR`) and a 404 are final — no retries. */
export function useFileRefSection(itemId: string | undefined, ref: string | null) {
  return useQuery<FileRefSectionResponse, Error>({
    queryKey: workspaceItemFileRefKeys.section(itemId ?? "", ref ?? ""),
    queryFn: () => getFileRefSection(itemId as string, ref as string),
    enabled: !!itemId && !!ref,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
    retry: noRetryOn([403, 404, 410]),
  });
}
