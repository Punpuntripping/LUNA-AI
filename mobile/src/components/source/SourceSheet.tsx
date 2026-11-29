import { useCallback, useState } from "react";

import { ScrollSheet } from "@/components/ScrollSheet";
import { modalCoordinator } from "@/lib/modal-coordinator";

import { SourceReader } from "./SourceReader";

export interface SourceSheetProps {
  /** The report whose citation is open. */
  itemId: string;
  /** The open citation; null = closed. */
  n: number | null;
  onClose: () => void;
  /**
   * The reader leaves for another screen (the plans, the in-app browser):
   * runs once this sheet has closed and its Modal has settled. A host inside
   * the ArtifactSheet passes its own, to save the list's scroll first
   * (`onLeave`), as it does before a child report. Default: go.
   */
  onNavigate?: (go: () => void) => void;
}

function go(next: () => void) {
  next();
}

/**
 * A report's `[n]` / «عرض المصدر» (owner, 2026-11-29): the same reader as the
 * `/source/{itemId}/{n}` page (SourceReader), in a ScrollSheet titled
 * «المرجع n» like the page header. Over the ArtifactSheet it is a second
 * Modal on top of it (as FileRefSectionSheet). The page stays for every
 * other entry point — the chat's `[n]`, deep links, push.
 */
export function SourceSheet({ itemId, n, onClose, onNavigate = go }: SourceSheetProps) {
  // Keep the last citation while the sheet slides away (state adjusted during
  // render, as FileRefSectionSheet does), so it never empties on its way down.
  const [last, setLast] = useState<number | null>(n);
  if (n !== null && n !== last) setLast(n);
  const shown = n ?? last;

  const leave = useCallback(
    (next: () => void) => {
      onClose();
      // iOS refuses to present/push while a modal is still dismissing.
      modalCoordinator.whenSettled(() => onNavigate(next));
    },
    [onClose, onNavigate],
  );

  return (
    <ScrollSheet
      visible={n !== null}
      onClose={onClose}
      title={shown !== null ? `المرجع ${shown}` : ""}
      testID="source-sheet"
      renderScroller={(onContentSizeChange) =>
        shown !== null ? (
          <SourceReader
            key={`${itemId}:${shown}`}
            itemId={itemId}
            n={shown}
            sheet={{ back: onClose, leave, onContentSizeChange }}
          />
        ) : null
      }
    />
  );
}
