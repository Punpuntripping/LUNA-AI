import { useMemo, useState, type ReactNode } from "react";
import { StyleSheet, View } from "react-native";

import { useAngleMapList, useAngleMaps, useFilesStatus } from "@/files/use-files";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { ANGLES_SLOT, type FilesView } from "./angles-slot";
import { stackedAngleMaps } from "./files-model";

/**
 * The pane's «الملفات» tab frame (web angles/PaneFilesTab, owner 2026-11-24):
 * when the conversation has angle maps (and WP-C's components are mounted in
 * `ANGLES_SLOT`), the switch «الخيوط» | «الملفات» shows, open on «الملفات» (the
 * file list, `children`); «الخيوط» = its maps stacked, newest first — the full
 * maps load only once «الخيوط» is chosen. No maps (or the feature off for the
 * user): the file list alone, as before.
 */
export function PaneFilesTab({ conversationId, children }: { conversationId: string; children: ReactNode }) {
  const { colours } = useTheme();
  const { angleMaps } = useFilesStatus();
  const { ViewSwitch, PaneStack } = ANGLES_SLOT;
  const anglesUi = ViewSwitch !== null && PaneStack !== null;
  const list = useAngleMapList(conversationId);
  const summaries = useMemo(
    () => (angleMaps && anglesUi ? (list.data?.maps ?? []) : []),
    [angleMaps, anglesUi, list.data],
  );
  const [view, setView] = useState<FilesView>("files");
  const ids = useMemo(() => (view === "angles" ? summaries.map((m) => m.map_id) : []), [view, summaries]);
  const details = useAngleMaps(ids);

  if (summaries.length === 0 || !ViewSwitch || !PaneStack) return <>{children}</>;

  const { maps, allFailed } = stackedAngleMaps(details);
  return (
    <View style={styles.root}>
      <View style={[styles.switchBar, { borderBottomColor: withAlpha(colours.border, 0.6) }]}>
        <ViewSwitch value={view} onChange={setView} />
      </View>
      <View style={styles.root}>{view === "angles" ? <PaneStack maps={maps} error={allFailed} /> : children}</View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  switchBar: { alignItems: "center", paddingHorizontal: 8, paddingVertical: 8, borderBottomWidth: StyleSheet.hairlineWidth },
});
