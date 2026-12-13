import { useQueries, useQuery, type UseQueryResult } from "@tanstack/react-query";
import { ApiClientError, workspaceApi } from "@/lib/api";
import {
  orderFileRefs,
  type FileRefRow,
  type FileRefSectionResponse,
  type WorkspaceItemFileRefsResponse,
} from "@/lib/contracts";

/**
 * «من مستنداتك» (``.claude/plans/aggregator_file_refs.md`` §4.6): the rows of
 * ``workspace_item_file_refs`` for one ``agent_search`` report — what its
 * ``[F1·S7]`` / ``[F1]`` tags point at. Shaped like
 * ``use-workspace-item-references``: written once at publish, never edited, so
 * ``staleTime: Infinity`` and no refetch on focus / mount.
 *
 * Never gated: it is the user's own file. A 404 (the item is not the caller's,
 * or a backend without the route) is an answer, not a failure — no retries.
 */
export const workspaceItemFileRefKeys = {
  all: ["workspace-item-file-refs"] as const,
  byItem: (itemId: string) => [...workspaceItemFileRefKeys.all, itemId] as const,
  section: (itemId: string, ref: string) =>
    [...workspaceItemFileRefKeys.all, itemId, "section", ref] as const,
};

function noRetryOn(statuses: number[]) {
  return (failureCount: number, error: unknown) =>
    !(error instanceof ApiClientError && statuses.includes(error.status)) &&
    failureCount < 2;
}

/** The report's file refs in ``position`` order; ``[]`` while loading or on error. */
export function useWorkspaceItemFileRefs(itemId: string | undefined) {
  return useQuery<WorkspaceItemFileRefsResponse, Error, FileRefRow[]>({
    queryKey: workspaceItemFileRefKeys.byItem(itemId ?? ""),
    queryFn: () => workspaceApi.listFileRefs(itemId!),
    enabled: !!itemId,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnMount: false,
    retry: noRetryOn([403, 404]),
    select: (data) => orderFileRefs(data.file_refs ?? []),
  });
}

export interface ItemsFileRefs {
  /** One entry per id, in order: its rows in ``position`` order, or
   *  ``undefined`` while loading / on error (a 404 is final). */
  rowsPerItem: (FileRefRow[] | undefined)[];
  /** Some request has not answered yet. */
  pending: boolean;
}

/**
 * The file refs of several reports at once — the «من مستنداتك» group of the
 * «افتح …» button under an answer (sources_button_outputs.md §1). Same cache
 * entries as {@link useWorkspaceItemFileRefs} (key, fetch and «never stale»
 * rules), so a report opened in the pane and the button share one request.
 */
export function useWorkspaceItemsFileRefs(itemIds: readonly string[]): ItemsFileRefs {
  return useQueries({
    queries: itemIds.map((itemId) => ({
      queryKey: workspaceItemFileRefKeys.byItem(itemId),
      queryFn: () => workspaceApi.listFileRefs(itemId),
      staleTime: Infinity,
      refetchOnWindowFocus: false,
      refetchOnMount: false,
      retry: noRetryOn([403, 404]),
    })),
    combine: combineFileRefRows,
  });
}

/** Module-level, so `useQueries` re-combines only when a result changes. */
function combineFileRefRows(
  results: UseQueryResult<WorkspaceItemFileRefsResponse, Error>[],
): ItemsFileRefs {
  return {
    rowsPerItem: results.map((r) => (r.data ? orderFileRefs(r.data.file_refs ?? []) : undefined)),
    pending: results.some((r) => r.isPending),
  };
}

/**
 * One cited section's text, fetched when the popup opens (``ref`` set). A 410
 * («لم يعد هذا الملف متاحًا») and a 404 are final — no retries.
 */
export function useFileRefSection(itemId: string | undefined, ref: string | null) {
  return useQuery<FileRefSectionResponse, Error>({
    queryKey: workspaceItemFileRefKeys.section(itemId ?? "", ref ?? ""),
    queryFn: () => workspaceApi.getFileRefSection(itemId!, ref!),
    enabled: !!itemId && !!ref,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
    retry: noRetryOn([403, 404, 410]),
  });
}

/** True when the section route answered 410 — the attachment was deleted on purpose. */
export function isFileRefGone(error: unknown): boolean {
  return error instanceof ApiClientError && error.status === 410;
}
