import { useState, type ReactNode } from "react";
import { StyleSheet, View } from "react-native";

import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { DEFAULT_FILES_VIEW, type FilesView } from "./angles-model";
import { AnglesStack } from "./AnglesViews";
import { FilesViewSwitch } from "./FilesViewSwitch";
import { useAngleMapSummaries, useStackedAngleMaps } from "./use-angles";

export interface PaneFilesTabProps {
  conversationId: string;
  /** The pane's file list («الملفات»). */
  children: ReactNode;
  /**
   * The file a chat chip highlights, if the host has that concept (the web's
   * chat-store `highlightedItemId`): a new one brings «الملفات» forward, so the
   * highlighted card is on screen. Omit when the app has no highlight.
   */
  highlightedItemId?: string | null;
}

/**
 * The pane's «الملفات» tab (port of the web's PaneFilesTab — angle_map_ui.md
 * rev 3): when the conversation has angle maps, the switch «الخيوط» |
 * «الملفات» shows, open on «الملفات» (the file list, `children`); «الخيوط» =
 * its maps stacked, newest first, loaded only once chosen. No maps (or
 * «الخيوط» off for the user, or still loading): the file list alone, exactly
 * as before.
 *
 * Fills its parent (`flex: 1`). The switch row stays above the list (the
 * list keeps its own scroller — FlashList / ScrollView — underneath).
 */
export function PaneFilesTab({ conversationId, children, highlightedItemId = null }: PaneFilesTabProps) {
  const { colours } = useTheme();
  const { maps: summaries } = useAngleMapSummaries(conversationId);
  const [view, setView] = useState<FilesView>(DEFAULT_FILES_VIEW);
  const { maps, allFailed } = useStackedAngleMaps(summaries, view === "angles");

  // A newly highlighted file → «الملفات» (state adjusted during render, so
  // the stack never paints a frame over the highlighted card).
  const [seenHighlight, setSeenHighlight] = useState(highlightedItemId);
  if (highlightedItemId !== seenHighlight) {
    setSeenHighlight(highlightedItemId);
    if (highlightedItemId && view !== "files") setView("files");
  }

  if (summaries.length === 0) return <>{children}</>;

  return (
    <View style={styles.root}>
      <View style={[styles.switchRow, { borderBottomColor: withAlpha(colours.border, 0.6) }]}>
        <FilesViewSwitch value={view} onChange={setView} />
      </View>
      {view === "angles" ? <AnglesStack maps={maps} error={allFailed} /> : children}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
  switchRow: {
    flexDirection: "row",
    justifyContent: "center",
    borderBottomWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 8,
    paddingVertical: 8,
  },
});
