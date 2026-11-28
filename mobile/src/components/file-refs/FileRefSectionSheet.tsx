import { router } from "expo-router";
import { useEffect, useMemo, useState } from "react";
import { Animated, Pressable, ScrollView, StyleSheet, useWindowDimensions, View } from "react-native";

import { FILE_REFS_AR, stripMarkdownImages, type FileRefRow } from "@contracts";

import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { IconButton } from "@/components/IconButton";
import { Markdown } from "@/components/markdown/Markdown";
import { libraryFileHref } from "@/files/hrefs";
import { isFileRefGone, useFileRefSection } from "@/files/use-files";
import { modalCoordinator } from "@/lib/modal-coordinator";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { fileRefSheetBody, fileRefSheetMeta, fileRefSheetTitle } from "./file-refs-model";

export interface FileRefSectionSheetProps {
  /** The report (`agent_search` item) whose ref is open. */
  itemId: string;
  /** The ref being shown (`useReportFileRefs().openRow`); null = closed. */
  row: FileRefRow | null;
  onClose: () => void;
  /**
   * «افتح الملف» — runs once this sheet has closed and its Modal has settled.
   * Default: push the file in «الملفات» (`libraryFileHref`). A host inside the
   * ArtifactSheet passes its own, to save the list's scroll first (`onLeave`)
   * exactly as it does before opening a source.
   */
  onOpenFile?: (filesItemId: string) => void;
}

/** Web `max-h-[85dvh]`. */
const MAX_HEIGHT_RATIO = 0.85;

function openInFiles(filesItemId: string) {
  router.push(libraryFileHref(filesItemId));
}

/**
 * The sheet of a file ref (port of the web's FileRefSectionDialog.tsx — a
 * bottom sheet where the web shows a dialog): title = the section's
 * description, then the document, «القسم 7», pages, owner, «قدّمه», and the
 * section's text from its top (no highlight, D5). «افتح الملف» opens the file
 * in «الملفات» when it is still listed there. A 410 = the attachment was
 * deleted on purpose → «لم يعد هذا الملف متاحًا».
 *
 * The header renders at once from the list row; the route's answer replaces it
 * when it lands.
 */
export function FileRefSectionSheet({ itemId, row, onClose, onOpenFile = openInFiles }: FileRefSectionSheetProps) {
  const { colours, radius } = useTheme();
  const { height } = useWindowDimensions();
  // Keep the last row while the sheet slides away (state adjusted during
  // render, as ArtifactSheet does), so it never empties on its way down.
  const [last, setLast] = useState<FileRefRow | null>(row);
  if (row !== null && row !== last) setLast(row);
  const shown = row ?? last;

  const { data, error, isLoading } = useFileRefSection(itemId, shown?.ref_id ?? null);
  const gone = isFileRefGone(error) || shown?.available === false;
  const head = data ?? shown;
  const text = useMemo(() => stripMarkdownImages(data?.content_md ?? "").trim(), [data]);
  const body = fileRefSheetBody({ gone, loading: isLoading, error: error != null, text });
  const filesItemId = !gone ? (data?.files_item_id ?? null) : null;

  const openFile = (id: string) => {
    onClose();
    // iOS refuses to present/push while a modal is still dismissing.
    modalCoordinator.whenSettled(() => onOpenFile(id));
  };

  return (
    <Sheet visible={row !== null} onClose={onClose} testID="file-ref-sheet">
      {head ? (
        <View style={{ maxHeight: Math.round(height * MAX_HEIGHT_RATIO) }}>
          {/* Title + the dialog's close «×» stay above the scroll (a long
              section must never push «إغلاق» out of reach — AngleSectionSheet). */}
          <View style={styles.header}>
            <AppText variant="base" weight={600} accessibilityRole="header" style={styles.title}>
              {fileRefSheetTitle(head)}
            </AppText>
            <IconButton icon="close" label="إغلاق" size={18} colour={colours.textMuted} onPress={onClose} />
          </View>
          <ScrollView style={styles.scroll} contentContainerStyle={styles.body}>
            <View style={styles.meta}>
              {fileRefSheetMeta(head).map((part, i) => (
                <AppText key={i} variant="xs" tone="muted" style={styles.metaPart}>
                  {part}
                </AppText>
              ))}
            </View>

            <View
              style={[
                styles.textBox,
                {
                  borderColor: withAlpha(colours.border, 0.6),
                  backgroundColor: withAlpha(colours.surface2, 0.2),
                  borderRadius: radius.md,
                },
              ]}
            >
              {body === "gone" ? (
                <AppText variant="sm" tone="muted">
                  {FILE_REFS_AR.gone}
                </AppText>
              ) : body === "loading" ? (
                <LoadingLines />
              ) : body === "error" ? (
                <AppText variant="sm" tone="muted">
                  {FILE_REFS_AR.loadError}
                </AppText>
              ) : body === "text" ? (
                // The user's own text: tags in it are never chips (web: no renderFileRef here).
                <Markdown content={text} variant="reader" renderFileRef={null} />
              ) : (
                <AppText variant="sm" tone="muted">
                  {FILE_REFS_AR.emptySection}
                </AppText>
              )}
            </View>

            {filesItemId ? (
              <View style={styles.openRow}>
                {/* The one green «افتح …» button (OpenArtifactButton's look). */}
                <Pressable
                  testID="file-ref-open-file"
                  accessibilityRole="button"
                  accessibilityLabel={FILE_REFS_AR.openFile}
                  onPress={() => openFile(filesItemId)}
                  style={({ pressed }) => [
                    styles.openButton,
                    { backgroundColor: colours.primary, borderRadius: radius.default, opacity: pressed ? 0.85 : 1 },
                  ]}
                >
                  <Icon name="document" size={16} colour={colours.primaryFg} />
                  <AppText variant="sm" weight={600} style={{ color: colours.primaryFg }}>
                    {FILE_REFS_AR.openFile}
                  </AppText>
                </Pressable>
              </View>
            ) : null}
          </ScrollView>
        </View>
      ) : null}
    </Sheet>
  );
}

/** Web: three `h-4 rounded bg-muted/60 animate-pulse` bars, `aria-busy`. */
function LoadingLines() {
  const { colours, radius } = useTheme();
  const [opacity] = useState(() => new Animated.Value(1));
  useEffect(() => {
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(opacity, { toValue: 0.5, duration: 1000, useNativeDriver: true }),
        Animated.timing(opacity, { toValue: 1, duration: 1000, useNativeDriver: true }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [opacity]);
  return (
    <Animated.View style={[styles.loading, { opacity }]} accessibilityState={{ busy: true }}>
      {[0, 1, 2].map((i) => (
        <View key={i} style={[styles.bar, { backgroundColor: withAlpha(colours.surface2, 0.6), borderRadius: radius.sm }]} />
      ))}
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  // The sheet frame already pads 8 at the sides: 8 + 8 = the web's px-4.
  body: { paddingHorizontal: 8, paddingTop: 2, paddingBottom: 12, gap: 12 },
  header: { flexDirection: "row", alignItems: "flex-start", gap: 4, paddingStart: 8, paddingEnd: 2, paddingTop: 4 },
  // Web `text-base leading-7` (the close glyph's 44 box centres on this line);
  // flex: 1 — never shrink-wrapped (Naskh clipping at large font scales, QA F3).
  title: { flex: 1, lineHeight: 28, paddingTop: 8 },
  // Under the fixed header, inside the 85 % cap: shrinks, never grows.
  scroll: { flexGrow: 0, flexShrink: 1 },
  // Web: flex flex-wrap gap-x-2 gap-y-1 text-xs leading-5.
  meta: { flexDirection: "row", flexWrap: "wrap", columnGap: 8, rowGap: 4 },
  metaPart: { lineHeight: 20 },
  // Web: px-3 py-2.5.
  textBox: { borderWidth: 1, paddingHorizontal: 12, paddingVertical: 10 },
  loading: { gap: 8 },
  bar: { height: 16 },
  openRow: { alignItems: "center" },
  openButton: { flexDirection: "row", alignItems: "center", gap: 6, minHeight: 36, paddingHorizontal: 12 },
});
