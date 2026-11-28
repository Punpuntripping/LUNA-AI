import { useCallback, useMemo, useState } from "react";

import type { FileRefRow } from "@contracts";

import type { RenderFileRef } from "@/components/markdown/Markdown";
import { useWorkspaceItemFileRefs } from "@/files/use-files";

import { FileRefChip } from "./FileRefChip";
import { fileRefRowFor, indexFileRefs, listedFileRefs } from "./file-refs-model";

const NO_FILE_REFS: FileRefRow[] = [];

export interface ReportFileRefs {
  /** Every row, «من مستنداتك» order; `[]` while loading or on a failed read —
   *  the copy/export input (`appendReferencesForCopy(body, refs, rows)`). */
  rows: FileRefRow[];
  /** What «من مستنداتك» lists (`FileRefList`): a preview-locked report only
   *  the parts its visible text cites. */
  listed: FileRefRow[];
  /** For `Markdown` / `FileRefRenderProvider`: a chip for a ref with a row; a
   *  tag with none — still loading, a failed read, or a ref the publisher did
   *  not resolve — is hidden (display only). Identity-stable per rows. */
  renderFileRef: RenderFileRef;
  /** The row whose sheet is open (`FileRefSectionSheet row`); null = closed. */
  openRow: FileRefRow | null;
  /** A chip or a list line was tapped (`row.ref_id`). */
  open: (ref: string) => void;
  close: () => void;
}

/**
 * «من مستنداتك» for one `agent_search` report — the web AgentSearchViewer's
 * wiring (aggregator_file_refs.md §4.6) in one hook: the rows behind the body's
 * `[F3·S7]` / `[F3]` tags (`GET /workspace/{id}/file-refs`, never gated), the
 * chip renderer, the listed rows and which sheet is open.
 *
 * `locked` / `content`: a preview-locked report and its VISIBLE part
 * (`wiPreviewVisibleContent`) — only the refs that part cites are listed.
 */
export function useReportFileRefs(
  itemId: string | undefined,
  { locked = false, content = "" }: { locked?: boolean; content?: string } = {},
): ReportFileRefs {
  const { data } = useWorkspaceItemFileRefs(itemId);
  const rows = data ?? NO_FILE_REFS;
  const index = useMemo(() => indexFileRefs(rows), [rows]);
  const listed = useMemo(() => listedFileRefs(rows, locked, content), [rows, locked, content]);
  const [openRef, setOpenRef] = useState<string | null>(null);

  const renderFileRef = useCallback<RenderFileRef>(
    (ref) => {
      const row = fileRefRowFor(index, ref);
      return row ? <FileRefChip row={row} onOpen={setOpenRef} /> : null;
    },
    [index],
  );
  const close = useCallback(() => setOpenRef(null), []);
  const openRow = useMemo(() => fileRefRowFor(index, openRef), [index, openRef]);

  return { rows, listed, renderFileRef, openRow, open: setOpenRef, close };
}
