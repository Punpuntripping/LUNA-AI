import { useMemo } from "react";

import type { AngleMap, AngleMapSummary } from "@contracts";

import { useAngleMapList, useAngleMaps, useFilesStatus } from "@/files/use-files";

import { stackedMaps } from "./angles-model";

// The «الخيوط» reads the /files screen and the pane need, on P0's hooks —
// the same rules the web inlines in FilesPage / PaneFilesTab.

export interface AngleMapSummaries {
  /** The maps as light rows, newest first; [] while «الخيوط» is off or loading. */
  maps: AngleMapSummary[];
  /** The switch «الخيوط» | «الملفات» shows only when there is at least one map. */
  hasAngles: boolean;
  /** «الخيوط» is on and the list is still loading — a page waits for it, so the
   *  switch never pops in above the file list (web FilesPage). */
  isLoading: boolean;
}

/** The user's maps (`conversationId` omitted — /files) or one conversation's
 *  (the pane, the «افتح المصادر» list). `enabled: false` asks nothing yet. */
export function useAngleMapSummaries(
  conversationId?: string | null,
  options: { enabled?: boolean } = {},
): AngleMapSummaries {
  const { angleMaps } = useFilesStatus();
  const list = useAngleMapList(conversationId, options);
  const maps = useMemo(() => (angleMaps ? (list.data?.maps ?? []) : []), [angleMaps, list.data]);
  return { maps, hasAngles: maps.length > 0, isLoading: angleMaps && list.isLoading };
}

/**
 * The pane's stack: the listed maps in full, in list order — asked only while
 * `enabled` (the web loads them once «الخيوط» is chosen; «الملفات» is the
 * default). A map still loading is `null`; one that no longer opens is left out.
 */
export function useStackedAngleMaps(
  summaries: readonly AngleMapSummary[],
  enabled: boolean,
): { maps: (AngleMap | null)[]; allFailed: boolean } {
  const ids = useMemo(() => (enabled ? summaries.map((m) => m.map_id) : []), [enabled, summaries]);
  const details = useAngleMaps(ids);
  return stackedMaps(details);
}
