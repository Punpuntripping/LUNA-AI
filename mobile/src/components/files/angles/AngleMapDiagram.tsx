import { useMemo, useState } from "react";
import { Pressable, ScrollView, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import { ANGLE_KIND_LABELS, ANGLE_KINDS, angleMapRows, coerceAngleKind, type AngleKind, type AngleMap } from "@contracts";

import { AppText } from "@/components/AppText";
import { ANGLES_COPY } from "@/files/copy";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { angleKindColours } from "./angle-style";
import { cellChips, diagramLayout, rowLine } from "./angles-model";

export interface AngleMapDiagramProps {
  map: AngleMap;
  /** The angle whose row is highlighted, or null. */
  selected: number | null;
  /** A row's title was tapped. */
  onSelect: (seq: number) => void;
  /** A section number was tapped. */
  onOpenSection: (ref: string) => void;
}

/** The grid's outer border (the web's `border`): the space inside it is what the columns share. */
const FRAME_BORDER = 1;

/**
 * The angle map drawn as the owner's mock-up (port of the web's
 * AngleMapDiagram — plain views, no SVG): the message's documents are the
 * columns, each angle is a row. A row's cells hold the numbers of the angle's
 * sections in each document, and one straight line in the angle's colour runs
 * along the row from the first document it reaches to the last. Tap a number
 * for the section's text, a row's title for its card. Same widths as the web:
 * when the documents don't fit (3+ on a phone) the grid scrolls sideways under
 * «اسحب لرؤية بقية المستندات ←».
 */
export function AngleMapDiagram({ map, selected, onSelect, onOpenSection }: AngleMapDiagramProps) {
  const { colours, radius } = useTheme();
  const rows = useMemo(() => angleMapRows(map), [map]);
  const docs = useMemo(() => [...map.documents].sort((a, b) => a.index - b.index), [map.documents]);
  const [available, setAvailable] = useState(0);
  const layout = diagramLayout(available, docs.length);
  const { single, labelWidth, columnWidth, width, overflowing } = layout;

  const grid = (
    <View style={{ width }}>
      {!single ? (
        <View style={[styles.docHeader, { borderBottomColor: colours.border, backgroundColor: withAlpha(colours.surface2, 0.3) }]}>
          <View style={{ width: labelWidth }} />
          {docs.map((d) => (
            <View key={d.index} style={[styles.docCell, { width: columnWidth }]}>
              <View style={[styles.docIndex, { backgroundColor: colours.surface2, borderRadius: radius.default }]}>
                <AppText variant="xs" weight={600} align="center" style={styles.tabular}>
                  {d.index}
                </AppText>
              </View>
              <AppText variant="xs" numberOfLines={2} align="center">
                {d.title}
              </AppText>
            </View>
          ))}
        </View>
      ) : null}

      {rows.map((row, i) => {
        const kind = coerceAngleKind(row.angle.kind);
        const tint = angleKindColours(colours, kind);
        const active = selected === row.angle.seq;
        const line = rowLine(row, layout);
        return (
          <View
            key={row.angle.seq}
            style={[
              styles.row,
              i > 0 && { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: withAlpha(colours.border, 0.6) },
              active && { backgroundColor: withAlpha(colours.surface2, 0.5) },
            ]}
          >
            {line ? (
              <View
                pointerEvents="none"
                style={[styles.line, { start: line.start, width: line.width, backgroundColor: tint.line }]}
              />
            ) : null}
            <Pressable
              accessibilityRole="button"
              accessibilityState={{ selected: active }}
              accessibilityLabel={`${row.angle.seq} ${row.angle.title}`}
              onPress={() => onSelect(row.angle.seq)}
              style={({ pressed }) => [
                styles.label,
                { width: labelWidth },
                pressed && { backgroundColor: withAlpha(colours.surface2, 0.4) },
              ]}
              testID={`angle-row-${row.angle.seq}`}
            >
              <AngleNumber seq={row.angle.seq} kind={kind} style={styles.labelNumber} />
              <AppText variant="xs" numberOfLines={2} style={styles.fill}>
                {row.angle.title}
              </AppText>
            </Pressable>
            {row.cells.map((cell) => {
              const { shown, more } = cellChips(cell.sections);
              return (
                <View key={cell.document} style={[styles.cell, { width: columnWidth }, single ? styles.cellStart : styles.cellCentre]}>
                  {shown.map((s) => (
                    <Pressable
                      key={s.ref}
                      accessibilityRole="button"
                      accessibilityLabel={`${ANGLES_COPY.sectionLabel(s.seq)} — ${s.what}`}
                      onPress={() => onOpenSection(s.ref)}
                      hitSlop={{ top: 6, bottom: 6 }}
                      style={({ pressed }) => [
                        styles.chip,
                        {
                          borderColor: tint.chipBorder,
                          borderRadius: radius.md,
                          backgroundColor: pressed ? colours.surface2 : colours.surface1,
                        },
                      ]}
                    >
                      <AppText variant="xs" weight={600} align="center" style={[styles.tabular, { color: tint.text }]}>
                        {s.seq}
                      </AppText>
                    </Pressable>
                  ))}
                  {more > 0 ? (
                    <Pressable
                      accessibilityRole="button"
                      accessibilityLabel={`+${more}`}
                      onPress={() => onSelect(row.angle.seq)}
                      hitSlop={{ top: 6, bottom: 6 }}
                      style={({ pressed }) => [styles.more, pressed && { opacity: 0.6 }]}
                    >
                      <AppText variant="xs" tone="muted" style={styles.ltr}>
                        {`+${more}`}
                      </AppText>
                    </Pressable>
                  ) : null}
                </View>
              );
            })}
          </View>
        );
      })}
    </View>
  );

  return (
    <View accessibilityLabel={ANGLES_COPY.map}>
      {overflowing ? (
        <AppText variant="xs" tone="muted" style={styles.scrollHint}>
          {`${ANGLES_COPY.scrollHint} ←`}
        </AppText>
      ) : null}
      <View
        onLayout={(e) => setAvailable(Math.max(0, Math.floor(e.nativeEvent.layout.width - 2 * FRAME_BORDER)))}
        style={[
          styles.frame,
          { borderColor: colours.border, backgroundColor: colours.surface1, borderRadius: radius.default },
        ]}
      >
        {/* Nothing is laid out before the first measure (the web measures
            before paint): the columns would jump from a guessed width. */}
        {available > 0 ? (
          overflowing ? (
            <ScrollView horizontal showsHorizontalScrollIndicator bounces={false}>
              {grid}
            </ScrollView>
          ) : (
            grid
          )
        ) : null}
      </View>

      <View style={styles.legend}>
        {ANGLE_KINDS.map((k) => (
          <View key={k} style={styles.legendItem}>
            <View style={[styles.legendLine, { backgroundColor: angleKindColours(colours, k).line }]} />
            <AppText variant="xs" tone="muted">
              {ANGLE_KIND_LABELS[k]}
            </AppText>
          </View>
        ))}
        <AppText variant="xs" tone="muted" style={styles.legendHint}>
          {single ? ANGLES_COPY.mapHintSingle : ANGLES_COPY.mapHint}
        </AppText>
      </View>
    </View>
  );
}

/** The angle's number in a filled circle of its kind's colour. */
export function AngleNumber({ seq, kind, style }: { seq: number; kind: AngleKind; style?: StyleProp<ViewStyle> }) {
  const { colours } = useTheme();
  const tint = angleKindColours(colours, kind);
  return (
    <View style={[styles.number, { backgroundColor: tint.solidBg }, style]}>
      <AppText variant="xs" weight={700} align="center" style={[styles.numberText, { color: tint.solidFg }]}>
        {seq}
      </AppText>
    </View>
  );
}

const styles = StyleSheet.create({
  frame: { borderWidth: FRAME_BORDER, overflow: "hidden", direction: "rtl" },
  scrollHint: { marginBottom: 4 },
  docHeader: { flexDirection: "row", alignItems: "flex-end", borderBottomWidth: StyleSheet.hairlineWidth },
  docCell: { paddingHorizontal: 6, paddingVertical: 8, alignItems: "center", gap: 4 },
  docIndex: { width: 20, height: 20, alignItems: "center", justifyContent: "center" },
  row: { flexDirection: "row", alignItems: "stretch" },
  line: { position: "absolute", top: "50%", height: 2, marginTop: -1, borderRadius: 1 },
  label: { flexDirection: "row", alignItems: "flex-start", gap: 6, paddingHorizontal: 8, paddingVertical: 8 },
  labelNumber: { marginTop: 1 },
  fill: { flex: 1 },
  cell: {
    flexDirection: "row",
    flexWrap: "wrap",
    alignContent: "center",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 6,
    paddingVertical: 8,
  },
  cellStart: { justifyContent: "flex-start" },
  cellCentre: { justifyContent: "center" },
  chip: { minWidth: 28, borderWidth: 1, paddingHorizontal: 6, paddingVertical: 3 },
  more: { paddingHorizontal: 4, paddingVertical: 3 },
  tabular: { fontVariant: ["tabular-nums"] },
  ltr: { writingDirection: "ltr", fontVariant: ["tabular-nums"] },
  legend: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", columnGap: 12, rowGap: 4, marginTop: 8 },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 4 },
  legendLine: { width: 16, height: 2, borderRadius: 1 },
  // Its own line, like the web's long hint (a flex item that can't fit wraps whole).
  legendHint: { flexBasis: "100%" },
  number: { height: 20, minWidth: 20, borderRadius: 10, paddingHorizontal: 4, alignItems: "center", justifyContent: "center" },
  numberText: { lineHeight: 18, fontVariant: ["tabular-nums"] },
});
