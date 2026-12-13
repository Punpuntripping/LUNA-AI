import type { ReactNode } from "react";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  useWindowDimensions,
  View,
  type StyleProp,
  type ViewStyle,
} from "react-native";

import { SOURCE_OUTPUTS_AR } from "@contracts";

import type { ArtifactInfoMap } from "@/chat/use-workspace-lookup";
import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { WiBadge } from "@/components/workspace/WiBadge";
import { definiteArtifactName, wiAlias } from "@/components/workspace/workspace-model";
import { useTheme } from "@/theme/ThemeProvider";
import { threadColours } from "@/theme/thread";

import { sourceKindLabel, type OpenableCitedFile } from "./sources-model";

/** The list never covers more of the screen than this; longer ones scroll. */
const MAX_LIST_SHARE = 0.6;
/** Web SourcesMenu: a cited file with no title. */
const UNTITLED_FILE = "مستند مرفق";
/** Web SourcesMenu: «من مستنداتك» while the file refs are on their way. */
const FILES_LOADING = "جارٍ التحميل…";

export interface SourcesPickerProps {
  visible: boolean;
  onClose: () => void;
  /** The answer's outputs, in the button's order (`sourceButtonIds`). */
  ids: readonly string[];
  info: ArtifactInfoMap;
  /** «من مستنداتك» — the files those outputs cite (`openableCitedFiles`). */
  files: readonly OpenableCitedFile[];
  /** Their file refs are still loading — «جارٍ التحميل…» until a file shows. */
  filesPending: boolean;
  /** «الخيوط — n خيوط»; 0 = no row (`citedThreadCount`). */
  threadCount: number;
  /** Each runs after the sheet has started closing. */
  onOpenOutput: (itemId: string) => void;
  onOpenFile: (file: OpenableCitedFile) => void;
  onOpenThreads: () => void;
}

/**
 * The split button's ▾ list (sources_button_outputs.md §1; web SourcesButton `SourcesMenu`):
 * the answer's outputs — title, a small kind label («بحث شامل» / «بحث عميق» /
 * «نتيجة البحث» / «مسودة») and the WI badge; under a separator «من مستنداتك»,
 * one mauve row per file they cite (title · «3 أقسام» · WI badge), then
 * «الخيوط — n خيوط» (a mauve and a sky dot) when a cited file has threads. A
 * Sheet like ActionSheet (same rows, «إلغاء» last); the kind label sits under
 * the title (a phone row is too narrow for both on one line), and the rows
 * scroll when they outgrow 60% of the screen.
 */
export function SourcesPicker({
  visible,
  onClose,
  ids,
  info,
  files,
  filesPending,
  threadCount,
  onOpenOutput,
  onOpenFile,
  onOpenThreads,
}: SourcesPickerProps) {
  const { colours, radius } = useTheme();
  const { height } = useWindowDimensions();
  const press = (run: () => void) => () => {
    onClose();
    run();
  };
  const showFiles = files.length > 0 || filesPending;

  return (
    <Sheet visible={visible} onClose={onClose} testID="open-artifact-picker">
      <AppText variant="sm" weight={600} tone="muted" numberOfLines={2} accessibilityRole="header" style={styles.title}>
        المصادر
      </AppText>
      <ScrollView style={{ maxHeight: Math.round(height * MAX_LIST_SHARE) }} bounces={false}>
        {ids.map((id) => {
          const entry = info.get(id);
          const title = entry?.title || definiteArtifactName(entry);
          const kind = sourceKindLabel(entry);
          return (
            <Row
              key={id}
              testID={`open-artifact-picker-${id}`}
              label={[title, kind, wiAlias(entry?.wiSeq)].filter(Boolean).join("، ")}
              onPress={press(() => onOpenOutput(id))}
              lead={
                <Icon name={entry?.kind === "agent_writing" ? "draft" : "deepSearch"} size={20} colour={colours.textMuted} />
              }
              trailing={<WiBadge seq={entry?.wiSeq} />}
            >
              <AppText variant="base" numberOfLines={2}>
                {title}
              </AppText>
              {kind ? (
                <AppText variant="xs" tone="muted">
                  {kind}
                </AppText>
              ) : null}
            </Row>
          );
        })}

        {showFiles ? (
          <>
            <View style={[styles.separator, { backgroundColor: colours.border }]} />
            <AppText variant="xs" weight={600} tone="muted" accessibilityRole="header" style={styles.groupTitle}>
              {SOURCE_OUTPUTS_AR.filesGroup}
            </AppText>
            {files.length === 0 ? (
              <View style={styles.loading} accessibilityState={{ busy: true }}>
                <ActivityIndicator size="small" color={colours.textMuted} />
                <AppText variant="sm" tone="muted">
                  {FILES_LOADING}
                </AppText>
              </View>
            ) : (
              files.map((file) => {
                const title = file.doc_title.trim() || UNTITLED_FILE;
                const sections = SOURCE_OUTPUTS_AR.sections(file.section_count);
                return (
                  // The user's own material is mauve everywhere (their bubble,
                  // the «من مستنداتك» squares in a report): the file-ref tokens.
                  <Row
                    key={file.wi_seq}
                    testID={`open-artifact-file-${file.wi_seq}`}
                    label={[title, sections, wiAlias(file.wi_seq)].filter(Boolean).join("، ")}
                    onPress={press(() => onOpenFile(file))}
                    lead={<Icon name="document" size={18} colour={colours.fileRefFg} />}
                    trailing={<WiBadge seq={file.wi_seq} />}
                    background={colours.fileRefBg}
                    pressedBackground={colours.fileRefHover}
                    style={[styles.fileRow, { borderRadius: radius.md }]}
                  >
                    <AppText variant="base" numberOfLines={2} style={{ color: colours.fileRefFg }}>
                      {title}
                    </AppText>
                    <AppText variant="xs" style={[styles.sections, { color: colours.fileRefFg }]}>
                      {sections}
                    </AppText>
                  </Row>
                );
              })
            )}
            {threadCount > 0 ? (
              <Row
                testID="open-artifact-threads"
                label={SOURCE_OUTPUTS_AR.threads(threadCount)}
                onPress={press(onOpenThreads)}
                lead={<ThreadDots />}
              >
                <AppText variant="base">{SOURCE_OUTPUTS_AR.threads(threadCount)}</AppText>
              </Row>
            ) : null}
          </>
        ) : null}
      </ScrollView>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="إلغاء"
        onPress={onClose}
        style={({ pressed }) => [styles.row, styles.cancel, pressed && { backgroundColor: colours.surface2 }]}
      >
        <AppText variant="base" weight={600} tone="muted" align="center" style={styles.cancelLabel}>
          إلغاء
        </AppText>
      </Pressable>
    </Sheet>
  );
}

/** One row: a fixed lead slot (so every label starts at the same edge), the
 *  labels across the row's width, the trailing badge. */
function Row({
  testID,
  label,
  onPress,
  lead,
  trailing,
  background,
  pressedBackground,
  style,
  children,
}: {
  testID: string;
  label: string;
  onPress: () => void;
  lead: ReactNode;
  trailing?: ReactNode;
  background?: string;
  pressedBackground?: string;
  style?: StyleProp<ViewStyle>;
  children: ReactNode;
}) {
  const { colours } = useTheme();
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={label}
      onPress={onPress}
      style={({ pressed }) => [
        styles.row,
        style,
        { backgroundColor: pressed ? (pressedBackground ?? colours.surface2) : background },
      ]}
    >
      <View style={styles.lead}>{lead}</View>
      {/* flex: 1, never shrink-wrapped (Android cuts a shrink-wrapped Naskh
          label's last glyph at large font scales — ActionSheet, QA F3). */}
      <View style={styles.labels}>{children}</View>
      {trailing ?? null}
    </Pressable>
  );
}

/** «الخيوط»'s mark: the for / against pair — a mauve dot and a sky dot (web
 *  `bg-thread-mauve-line` / `bg-thread-sky-line`; never a sky fill). */
function ThreadDots() {
  const { colours } = useTheme();
  return (
    <View style={styles.dots} accessible={false} importantForAccessibility="no-hide-descendants">
      <View style={[styles.dot, { backgroundColor: threadColours(colours, "mauve").line }]} />
      <View style={[styles.dot, { backgroundColor: threadColours(colours, "sky").line }]} />
    </View>
  );
}

const styles = StyleSheet.create({
  // ActionSheet's title / row metrics.
  title: { paddingHorizontal: 12, paddingVertical: 8 },
  row: { flexDirection: "row", alignItems: "center", gap: 12, minHeight: 52, paddingHorizontal: 12, borderRadius: 10 },
  // Web `mt-0.5` between the mauve rows.
  fileRow: { marginTop: 2 },
  lead: { width: 24, alignItems: "center", justifyContent: "center" },
  labels: { flex: 1, paddingVertical: 6 },
  // Web `opacity-80` on the sections count.
  sections: { opacity: 0.8 },
  cancel: { justifyContent: "center" },
  cancelLabel: { flex: 1, paddingVertical: 6 },
  separator: { height: StyleSheet.hairlineWidth, marginHorizontal: 12, marginVertical: 6 },
  groupTitle: { paddingHorizontal: 12, paddingTop: 4, paddingBottom: 2 },
  loading: { flexDirection: "row", alignItems: "center", gap: 8, minHeight: 44, paddingHorizontal: 12 },
  dots: { flexDirection: "row", gap: 2 },
  dot: { width: 8, height: 8, borderRadius: 4 },
});
