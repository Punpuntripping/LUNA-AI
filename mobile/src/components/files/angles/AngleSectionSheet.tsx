import { useMemo, useState } from "react";
import { Pressable, ScrollView, StyleSheet, useWindowDimensions, View } from "react-native";

import {
  ANGLE_KIND_LABELS,
  angleDocumentLabel,
  angleMapSection,
  anglesOfSection,
  coerceAngleKind,
  formatSectionPages,
  stripMarkdownImages,
  type AngleMap,
} from "@contracts";

import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { PinnedTexts } from "@/components/files/PinnedTexts";
import { IconButton } from "@/components/IconButton";
import { Markdown } from "@/components/markdown/Markdown";
import { ANGLES_COPY } from "@/files/copy";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { AngleNumber } from "./AngleMapDiagram";
import { SideTag } from "./AngleCard";
import { angleKindColours } from "./angle-style";

export interface AngleSectionSheetProps {
  map: AngleMap;
  /** The open section's ref («D1.S7»); null = closed. */
  sectionRef: string | null;
  onClose: () => void;
  /** An angle resting on the section was tapped — show it on the map. */
  onSelectAngle: (seq: number) => void;
}

/**
 * One section's own text, opened from the map or a card (port of the web's
 * AngleSectionDialog — a bottom sheet on the phone, up to 85% of the screen,
 * scrolling inside): its document, number, pages, side, owner and «قدّمه»,
 * the text with «الإحالات» under it, and the angles resting on it (tap one to
 * show it on the map; the sheet closes).
 */
export function AngleSectionSheet({ map, sectionRef, onClose, onSelectAngle }: AngleSectionSheetProps) {
  // Keep the last section while the sheet slides away, so it never flashes
  // empty on its way down (state adjusted during render, not a ref).
  const [lastRef, setLastRef] = useState<string | null>(sectionRef);
  if (sectionRef !== null && sectionRef !== lastRef) setLastRef(sectionRef);
  const activeRef = sectionRef ?? lastRef;
  const section = activeRef ? angleMapSection(map, activeRef) : null;
  const visible = sectionRef !== null && angleMapSection(map, sectionRef) !== null;

  return (
    <Sheet visible={visible} onClose={onClose} testID="angle-section-sheet">
      {section && activeRef ? (
        <SectionSheetBody map={map} sectionRef={activeRef} onClose={onClose} onSelectAngle={onSelectAngle} />
      ) : null}
    </Sheet>
  );
}

function SectionSheetBody({
  map,
  sectionRef,
  onClose,
  onSelectAngle,
}: {
  map: AngleMap;
  sectionRef: string;
  onClose: () => void;
  onSelectAngle: (seq: number) => void;
}) {
  const { colours, radius } = useTheme();
  const { height } = useWindowDimensions();
  const section = angleMapSection(map, sectionRef);
  const angles = useMemo(() => anglesOfSection(map, sectionRef), [map, sectionRef]);
  const text = useMemo(() => stripMarkdownImages(section?.content_md ?? "").trim(), [section]);
  if (!section) return null;
  const document = map.documents.find((d) => d.index === section.document) ?? null;
  const pages = formatSectionPages(section.page_from, section.page_to);

  return (
    <View style={[styles.root, { maxHeight: Math.round(height * 0.85) }]}>
      <View style={styles.header}>
        <AppText variant="base" weight={600} accessibilityRole="header" style={styles.title}>
          {section.what || ANGLES_COPY.sectionLabel(section.seq)}
        </AppText>
        <IconButton icon="close" label={ANGLES_COPY.close} onPress={onClose} size={18} colour={colours.textMuted} />
      </View>

      <ScrollView style={styles.scroll} contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <View style={styles.meta}>
          {map.documents.length > 1 && document ? (
            <AppText variant="xs" tone="muted">
              {`${angleDocumentLabel(document.index)}: ${document.title}`}
            </AppText>
          ) : null}
          <AppText variant="xs" tone="muted">
            {ANGLES_COPY.sectionLabel(section.seq)}
          </AppText>
          {pages ? (
            <AppText variant="xs" tone="muted">
              {pages}
            </AppText>
          ) : null}
          {section.side ? <SideTag side={section.side} /> : null}
          {section.owner ? (
            <AppText variant="xs" tone="muted">
              {`${ANGLES_COPY.owner}: ${section.owner}`}
            </AppText>
          ) : null}
          {section.brought_by ? (
            <AppText variant="xs" tone="muted">
              {`${ANGLES_COPY.broughtBy}: ${section.brought_by}`}
            </AppText>
          ) : null}
        </View>

        <View
          style={[
            styles.body,
            {
              borderColor: withAlpha(colours.border, 0.6),
              backgroundColor: withAlpha(colours.surface2, 0.2),
              borderRadius: radius.md,
            },
          ]}
        >
          {text ? (
            <Markdown content={text} variant="reader" />
          ) : (
            <AppText variant="sm" tone="muted">
              {ANGLES_COPY.emptySection}
            </AppText>
          )}
          <PinnedTexts pins={section.pinned_texts} />
        </View>

        {angles.length > 0 ? (
          <View>
            <AppText variant="xs" weight={600} tone="muted" style={styles.anglesTitle}>
              {ANGLES_COPY.anglesOfSection}
            </AppText>
            <View style={styles.angles}>
              {angles.map((a) => {
                const kind = coerceAngleKind(a.kind);
                return (
                  <Pressable
                    key={a.seq}
                    accessibilityRole="button"
                    onPress={() => {
                      onSelectAngle(a.seq);
                      onClose();
                    }}
                    style={({ pressed }) => [
                      styles.angle,
                      { borderRadius: radius.md },
                      pressed && { backgroundColor: withAlpha(colours.surface2, 0.4) },
                    ]}
                  >
                    <AngleNumber seq={a.seq} kind={kind} style={styles.angleNumber} />
                    <AppText variant="sm" style={styles.fill}>
                      {a.title}
                      <AppText variant="xs" weight={600} style={{ color: angleKindColours(colours, kind).text }}>
                        {`  ${ANGLE_KIND_LABELS[kind]}`}
                      </AppText>
                    </AppText>
                  </Pressable>
                );
              })}
            </View>
          </View>
        ) : null}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { direction: "rtl" },
  header: { flexDirection: "row", alignItems: "flex-start", gap: 4, paddingStart: 12, paddingEnd: 2 },
  title: { flex: 1, paddingTop: 8 },
  scroll: { flexGrow: 0, flexShrink: 1 },
  content: { paddingHorizontal: 12, paddingTop: 4, paddingBottom: 8, gap: 16 },
  meta: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", columnGap: 8, rowGap: 4 },
  body: { borderWidth: 1, paddingHorizontal: 12, paddingVertical: 10 },
  anglesTitle: { marginBottom: 6 },
  angles: { gap: 4 },
  angle: { flexDirection: "row", alignItems: "flex-start", gap: 8, paddingHorizontal: 6, paddingVertical: 6 },
  angleNumber: { marginTop: 2 },
  fill: { flex: 1 },
});
