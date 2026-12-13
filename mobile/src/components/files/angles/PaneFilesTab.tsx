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
  /** The view it opens on — «الخيوط» from the «افتح المصادر» list's row;
   *  default «الملفات» (`DEFAULT_FILES_VIEW`). */
  initialView?: FilesView;
}

/**
 * The pane's «الملفات» tab (port of the web's PaneFilesTab — angle_map_ui.md
 * rev 3): when the conversation has angle maps, the switch «الخيوط» |
 * «الملفات» shows, open on «الملفات» (the file list, `children`); «الخيوط» =
 * its maps stacked, newest first, loaded only once chosen. No maps (or
 * «الخيوط» off for the user, or still loading): the file list alone, exactly
 * as before.
 *
 * Fills its parent (`flex: 1`). The switch row stays above the list; under it
 * either the list (its own FlashList) or `AnglesStack` (its own scroller) —
 * never one inside the other. The web's «a highlighted file brings «الملفات»
 * forward» has no app counterpart (the app has no file highlight).
 */
export function PaneFilesTab({ conversationId, children, initialView = DEFAULT_FILES_VIEW }: PaneFilesTabProps) {
  const { colours } = useTheme();
  const { maps: summaries } = useAngleMapSummaries(conversationId);
  const [view, setView] = useState<FilesView>(initialView);
  const { maps, allFailed } = useStackedAngleMaps(summaries, view === "angles");

  if (summaries.length === 0) return <>{children}</>;

  return (
    <View style={styles.root}>
      <View style={[styles.switchRow, { borderBottomColor: withAlpha(colours.border, 0.6) }]}>
        <FilesViewSwitch value={view} onChange={setView} />
      </View>
      <View style={styles.fill}>{view === "angles" ? <AnglesStack maps={maps} error={allFailed} /> : children}</View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
  fill: { flex: 1 },
  switchRow: {
    flexDirection: "row",
    justifyContent: "center",
    borderBottomWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 8,
    paddingVertical: 8,
  },
});
