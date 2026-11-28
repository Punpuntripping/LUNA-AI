import type { FilesStatusResponse } from "@contracts";

import { ApiError } from "@/api/errors";

// Pure rules behind the «الملفات» hooks (use-files.ts) — no React, so
// `npm test` covers them. Ports of frontend/hooks/use-files.ts and
// use-workspace-item-file-refs.ts.

/** What every user-visible part of «الملفات» keys off (`useFilesStatus`). */
export interface FilesStatus {
  /** «الملفات» is on for this user — an explicit `{ enabled: true }` only. */
  enabled: boolean;
  /** The answer is in (success or error): a page can choose between its body
   *  and not-found without flashing either. */
  settled: boolean;
  /** «الخيوط» (`ANGLE_MAP_UI_*`) — never without `enabled`. */
  angleMaps: boolean;
  /** «الإحالات» on the file + the «النصوص المثبّتة» card under «الملفات»
   *  (`FILE_PINNED_TEXTS_UI_*`) — never without `enabled`. */
  pinnedTexts: boolean;
}

/** Signed out / not asked: everything off, nothing pending. */
export const FILES_STATUS_OFF: FilesStatus = { enabled: false, settled: true, angleMaps: false, pinnedTexts: false };

/**
 * `GET /files/status` → the switches. Loading, an error, or anything but an
 * explicit `true` reads OFF, so the feature never flashes on and then away,
 * and a failed call leaves the app exactly as it was before the feature.
 */
export function readFilesStatus(data: FilesStatusResponse | undefined, settled: boolean): FilesStatus {
  const enabled = data?.enabled === true;
  return {
    enabled,
    settled,
    angleMaps: enabled && data?.angle_maps === true,
    pinnedTexts: enabled && data?.pinned_texts === true,
  };
}

/** A `/files*` call answered 404 `FEATURE_OFF`: the backend turned the feature
 *  off for this user (a rollback, or removal from `MY_FILES_USERS`). */
export function isFeatureOffError(err: unknown): boolean {
  return err instanceof ApiError && err.code === "FEATURE_OFF";
}

/** The cached status after a `/files` call said FEATURE_OFF: all of «الملفات» off. */
export function statusAfterFilesOff(): FilesStatusResponse {
  return { enabled: false };
}

/** …after an angle-map call said FEATURE_OFF: «الخيوط» alone goes off. */
export function statusAfterAngleMapsOff(prev: FilesStatusResponse | undefined): FilesStatusResponse | undefined {
  return prev ? { ...prev, angle_maps: false } : prev;
}

/** TanStack `retry`: never on these HTTP statuses (an answer, not a failure),
 *  else at most 2 retries — web `noRetryOn`. */
export function noRetryOn(statuses: readonly number[]): (failureCount: number, error: unknown) => boolean {
  return (failureCount, error) =>
    !(error instanceof ApiError && error.kind === "http" && statuses.includes(error.status)) && failureCount < 2;
}

/** The file-ref section route answered 410 — the attachment was deleted on
 *  purpose: show `FILE_REF_GONE_AR`, never a retry. */
export function isFileRefGone(err: unknown): boolean {
  return err instanceof ApiError && err.kind === "http" && err.status === 410;
}
