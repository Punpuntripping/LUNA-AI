import { router, type Href } from "expo-router";
import { memo, useMemo, useState } from "react";
import { Platform, Pressable, StyleSheet, View } from "react-native";

import { citedSourceFiles, SOURCE_OUTPUTS_AR } from "@contracts";

import type { ArtifactInfoMap } from "@/chat/use-workspace-lookup";
import { AppText } from "@/components/AppText";
import { useAngleMapSummaries } from "@/components/files/angles/use-angles";
import { Icon } from "@/components/Icon";
import { workspaceHref } from "@/components/workspace/hrefs";
import { wiAlias } from "@/components/workspace/workspace-model";
import { useWorkspaceItemsFileRefs } from "@/files/use-files";
import { modalCoordinator } from "@/lib/modal-coordinator";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import {
  citedThreadCount,
  fileRefSourceIds,
  openableCitedFiles,
  sourceButtonLabel,
  type OpenableCitedFile,
} from "./sources-model";
import { SourcesPicker } from "./SourcesPicker";

// «افتح ال…» under an answer — reopens an agent output in the ArtifactSheet
// (port of the web ArtifactChip, MessageBubble.tsx;
// .claude/plans/sources_button_outputs.md). The ids are the answer's OUTPUTS
// in the button's order (`sourceButtonIds`). The button names and opens the
// FIRST output («افتح البحث الشامل» on a «بحث شامل»), with its «WI-n» alias in
// dimmed text (the alias the reply may cite). A ▾ beside it ALWAYS opens the
// list — every answer, writer drafts included (owner 12-13: split button for
// all; no «افتح المصادر (n)» button). The list
// (SourcesPicker) ends with «من مستنداتك»: the files the listed reports cite
// (their `/file-refs`, the same cached query as the report's own «من
// مستنداتك»), each opening in «المخرجات» › «الملفات», and «الخيوط» when a
// cited file has threads (that view in «الملفات»). Web: SourcesButton.tsx.
//
// Too wide for the row (large font, narrow phone): the name wraps inside the
// button, the alias keeps its full width — never «WI-».

// The picker's Modal must finish dismissing before the ArtifactSheet Modal
// presents (iOS refuses a second modal mid-dismiss).
const PICKER_DISMISS_MS = 350;

/** Web `font-mono` for the alias (system monospace). */
const MONO = Platform.select({ ios: "Menlo", default: "monospace" });

export const OpenArtifactButton = memo(function OpenArtifactButton({
  messageId,
  conversationId,
  ids,
  info,
  onOpen,
}: {
  /** The answer this button sits under — keys the picker's open state. */
  messageId: string;
  conversationId: string;
  ids: string[];
  info: ArtifactInfoMap;
  onOpen: (itemId: string) => void;
}) {
  const { colours, radius } = useTheme();
  // Keyed by message id, not a boolean: FlashList recycles this component for
  // other rows, and an open picker must not follow the cell to another answer.
  const [pickerFor, setPickerFor] = useState<string | null>(null);

  // «من مستنداتك»: the files the listed reports cite — asked only for a report
  // whose body carries a file tag (one cached request each, shared with the
  // report's own «من مستنداتك»); a file whose attachment card is gone drops.
  const citingIds = useMemo(() => fileRefSourceIds(ids, info), [ids, info]);
  const { rowsPerItem, pending: filesPending } = useWorkspaceItemsFileRefs(citingIds);
  const files = useMemo(
    () => (citingIds.length > 0 ? openableCitedFiles(citedSourceFiles(rowsPerItem), info) : []),
    [citingIds.length, rowsPerItem, info],
  );
  // «الخيوط»: asked only once a file is cited; a plan without them has no maps.
  const { maps } = useAngleMapSummaries(conversationId, { enabled: files.length > 0 && !!conversationId });
  const threadCount = useMemo(() => citedThreadCount(files, maps), [files, maps]);

  if (ids.length === 0) return null;

  const alias = wiAlias(info.get(ids[0])?.wiSeq);
  const label = sourceButtonLabel(ids, info);
  const openPicker = () => setPickerFor(messageId);

  // «المخرجات» is another screen: push once the picker's Modal has settled.
  const leaveFor = (href: Href) => modalCoordinator.whenSettled(() => router.push(href));
  const openFile = (file: OpenableCitedFile) => leaveFor(workspaceHref(conversationId, { tab: "files", item: file.itemId }));
  const openThreads = () => leaveFor(workspaceHref(conversationId, { tab: "files", view: "angles" }));

  return (
    <View style={styles.wrap}>
      <Pressable
        testID="open-artifact"
        accessibilityRole="button"
        accessibilityLabel={alias ? `${label} ${alias}` : label}
        onPress={() => onOpen(ids[0])}
        style={({ pressed }) => [
          styles.button,
          { backgroundColor: colours.primary, opacity: pressed ? 0.85 : 1 },
          { borderTopStartRadius: radius.default, borderBottomStartRadius: radius.default },
        ]}
      >
        <Icon name="open" size={16} colour={colours.primaryFg} />
        <AppText variant="sm" weight={600} style={[styles.label, { color: colours.primaryFg }]}>
          {label}
        </AppText>
        {/* Plain dimmed text, not a WiBadge: inside the solid CTA a bordered
            pill would read as a second button (web). */}
        {alias ? (
          <AppText variant="xs" style={[styles.alias, { color: colours.primaryFg }]}>
            {alias}
          </AppText>
        ) : null}
      </Pressable>
      {/* The split's ▾: same green, a thin light seam on its start side. */}
      <Pressable
        testID="open-artifact-more"
        accessibilityRole="button"
        accessibilityLabel={SOURCE_OUTPUTS_AR.moreSources}
        onPress={openPicker}
        style={({ pressed }) => [
          styles.more,
          {
            backgroundColor: colours.primary,
            borderStartColor: withAlpha(colours.primaryFg, 0.3),
            borderTopEndRadius: radius.default,
            borderBottomEndRadius: radius.default,
            opacity: pressed ? 0.85 : 1,
          },
        ]}
      >
        <Icon name="chevronDown" size={16} colour={colours.primaryFg} />
      </Pressable>
      <SourcesPicker
        visible={pickerFor === messageId}
        onClose={() => setPickerFor(null)}
        ids={ids}
        info={info}
        files={files}
        filesPending={filesPending}
        threadCount={threadCount}
        onOpenOutput={(id) => setTimeout(() => onOpen(id), PICKER_DISMISS_MS)}
        onOpenFile={openFile}
        onOpenThreads={openThreads}
      />
    </View>
  );
});

const styles = StyleSheet.create({
  // Row default `alignItems: stretch`: the ▾ is as tall as the button.
  wrap: { flexDirection: "row", marginTop: 12 },
  // flexShrink: never wider than the answer — the name wraps instead (web
  // `h-8` never needs to at its sizes; the paddingVertical only shows then).
  button: {
    flexDirection: "row",
    alignItems: "center",
    flexShrink: 1,
    gap: 6,
    minHeight: 40,
    paddingHorizontal: 14,
    paddingVertical: 4,
  },
  label: { flexShrink: 1 },
  // dir="ltr" font-mono text-xs opacity-70; its own width, never squeezed.
  alias: { flexShrink: 0, fontFamily: MONO, writingDirection: "ltr", opacity: 0.7 },
  // 40 wide: with the 40+ height a full touch target beside the label.
  more: { width: 40, alignItems: "center", justifyContent: "center", borderStartWidth: 1 },
});
