import { memo, useState } from "react";
import { Pressable, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import {
  ANGLE_KIND_LABELS,
  ANGLE_SIDE_LABELS,
  ANGLE_STRENGTH_LABELS,
  coerceAngleKind,
  coerceAngleStrength,
  isCrossDocumentAngle,
  type AngleMap,
  type AngleMapAngle,
  type AngleSectionRef,
} from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { ANGLES_COPY, FILES_INLINE_COPY } from "@/files/copy";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { AngleNumber } from "./AngleMapDiagram";
import type { ViewNode } from "./AngleScrollView";
import { angleKindColours, angleSideColours } from "./angle-style";
import { knownSectionRefs, sectionListRows, sectionRowLabel } from "./angles-model";

export interface AngleCardProps {
  map: AngleMap;
  angle: AngleMapAngle;
  selected: boolean;
  /** The map has 2+ documents: section rows name their document. */
  multiDocument: boolean;
  onShowOnMap: (seq: number) => void;
  onOpenSection: (ref: string) => void;
  /** The card's view, for scrolling to it from the map (null on unmount). */
  onCardRef?: (seq: number, node: ViewNode | null) => void;
}

/**
 * One angle (port of the web's AngleCard): number, kind, strength, «يربط بين
 * المستندات», «قد يكون خطأ قراءة», the party it serves; title, argument,
 * «سؤال البحث», «ما يضعفه», and the sections it rests on — each opens its
 * text. The card of the angle picked on the map is ringed.
 */
export const AngleCard = memo(function AngleCard({
  map,
  angle,
  selected,
  multiDocument,
  onShowOnMap,
  onOpenSection,
  onCardRef,
}: AngleCardProps) {
  const { colours, radius } = useTheme();
  const kind = coerceAngleKind(angle.kind);
  const strength = coerceAngleStrength(angle.strength);
  const tint = angleKindColours(colours, kind);

  return (
    // The ring (web `ring-2 ring-*-fg/60`) sits around the card; it is always
    // 2 pt wide (transparent when not picked) so picking never moves the layout.
    <View
      ref={(node) => {
        onCardRef?.(angle.seq, node);
        return () => onCardRef?.(angle.seq, null);
      }}
      collapsable={false}
      accessibilityLabel={angle.title}
      style={[styles.ring, { borderColor: selected ? tint.ring : "transparent", borderRadius: radius.default + 2 }]}
    >
      <View
        style={[
          styles.card,
          {
            borderColor: colours.border,
            borderStartColor: tint.fg,
            backgroundColor: colours.surface1,
            borderRadius: radius.default,
          },
        ]}
      >
        <View style={styles.chips}>
          <AngleNumber seq={angle.seq} kind={kind} />
          <View style={[styles.pill, { backgroundColor: tint.softBg }]}>
            <AppText variant="xs" weight={600} style={{ color: tint.softFg }}>
              {ANGLE_KIND_LABELS[kind]}
            </AppText>
          </View>
          <View accessibilityLabel={`${ANGLES_COPY.strength}: ${ANGLE_STRENGTH_LABELS[strength]}`} style={[styles.pill, styles.outlined, { borderColor: colours.border }]}>
            <AppText variant="xs" weight={strength === "strong" ? 600 : 400} tone={strength === "strong" ? "primary" : "muted"}>
              {ANGLE_STRENGTH_LABELS[strength]}
            </AppText>
          </View>
          {isCrossDocumentAngle(angle) ? (
            <View style={[styles.pill, styles.outlined, { borderColor: withAlpha(colours.infoFg, 0.5) }]}>
              <AppText variant="xs" weight={500} style={{ color: colours.infoFg }}>
                {ANGLES_COPY.crossDocument}
              </AppText>
            </View>
          ) : null}
          {angle.ocr_suspect ? <OcrSuspectPill /> : null}
          {angle.for_party ? (
            <AppText variant="xs" tone="muted">
              {`${ANGLES_COPY.forParty}: ${angle.for_party}`}
            </AppText>
          ) : null}
          <Pressable
            accessibilityRole="button"
            accessibilityState={{ selected }}
            onPress={() => onShowOnMap(angle.seq)}
            hitSlop={{ top: 4, bottom: 4 }}
            style={({ pressed }) => [
              styles.showOnMap,
              { borderRadius: radius.md },
              pressed && { backgroundColor: withAlpha(colours.surface2, 0.5) },
            ]}
            testID={`angle-show-on-map-${angle.seq}`}
          >
            <Icon name="mapPin" size={14} colour={colours.textMuted} />
            <AppText variant="xs" tone="muted">
              {ANGLES_COPY.showOnMap}
            </AppText>
          </Pressable>
        </View>

        <AppText variant="sm" weight={600} style={styles.title}>
          {angle.title}
        </AppText>
        {angle.argument ? (
          <AppText variant="sm" style={[styles.argument, { color: withAlpha(colours.textPrimary, 0.9) }]}>
            {angle.argument}
          </AppText>
        ) : null}

        {angle.legal_question ? (
          <View style={[styles.question, { backgroundColor: withAlpha(colours.surface2, 0.6), borderRadius: radius.md }]}>
            <AppText variant="sm">
              <AppText variant="sm" weight={600}>{`${ANGLES_COPY.legalQuestion}: `}</AppText>
              {angle.legal_question}
            </AppText>
          </View>
        ) : null}

        {angle.weakness ? (
          <AppText variant="sm" tone="muted" style={styles.weakness}>
            <AppText variant="sm" weight={600} tone="muted">{`${ANGLES_COPY.weakness}: `}</AppText>
            {angle.weakness}
          </AppText>
        ) : null}

        <SectionList
          map={map}
          refs={angle.sections}
          multiDocument={multiDocument}
          onOpenSection={onOpenSection}
          title={ANGLES_COPY.sections}
        />
      </View>
    </View>
  );
});

/** «قد يكون خطأ قراءة» — on an angle or a gap that rests on a figure the OCR could have misread. */
export function OcrSuspectPill() {
  const { colours } = useTheme();
  return (
    <View
      accessibilityLabel={ANGLES_COPY.ocrSuspect}
      accessibilityHint={ANGLES_COPY.ocrSuspectHint}
      style={[styles.pill, styles.ocr, { backgroundColor: colours.warningBg }]}
    >
      <Icon name="warning" size={12} colour={colours.warningFg} />
      <AppText variant="xs" weight={500} style={{ color: colours.warningFg }}>
        {ANGLES_COPY.ocrSuspect}
      </AppText>
    </View>
  );
}

export interface SectionListProps {
  map: AngleMap;
  refs: AngleSectionRef[];
  multiDocument: boolean;
  onOpenSection: (ref: string) => void;
  title?: string;
}

/** The sections an angle or a gap rests on — one row each, opening its text. */
export function SectionList({ map, refs, multiDocument, onOpenSection, title }: SectionListProps) {
  const { colours, radius } = useTheme();
  const [all, setAll] = useState(false);
  const known = knownSectionRefs(map, refs);
  if (known.length === 0) return null;
  const { shown, toggle } = sectionListRows(known, all);
  const divider = withAlpha(colours.border, 0.6);

  return (
    <View style={styles.sectionList}>
      {title ? (
        <AppText variant="xs" weight={600} tone="muted" style={styles.sectionListTitle}>
          {title}
        </AppText>
      ) : null}
      <View style={[styles.sectionRows, { borderColor: divider, borderRadius: radius.md }]}>
        {shown.map((r, i) => (
          <View
            key={r.ref}
            style={i > 0 ? { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: divider } : undefined}
          >
            <SectionRow map={map} sectionRef={r} multiDocument={multiDocument} onOpen={onOpenSection} />
          </View>
        ))}
      </View>
      {toggle ? (
        <Pressable
          accessibilityRole="button"
          onPress={() => setAll((v) => !v)}
          hitSlop={{ top: 8, bottom: 8 }}
          style={({ pressed }) => [styles.showAll, pressed && { opacity: 0.6 }]}
        >
          <AppText variant="xs" tone="link">
            {all ? FILES_INLINE_COPY.showLess : FILES_INLINE_COPY.showAll(known.length)}
          </AppText>
        </Pressable>
      ) : null}
    </View>
  );
}

function SectionRow({
  map,
  sectionRef,
  multiDocument,
  onOpen,
}: {
  map: AngleMap;
  sectionRef: AngleSectionRef;
  multiDocument: boolean;
  onOpen: (ref: string) => void;
}) {
  const { colours } = useTheme();
  const section = map.sections.find((s) => s.ref === sectionRef.ref);
  if (!section) return null;
  const side = sectionRef.side;
  const label = sectionRowLabel(section, multiDocument);
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={`${side ? `${ANGLE_SIDE_LABELS[side]} — ` : ""}${label} — ${section.what}`}
      onPress={() => onOpen(section.ref)}
      style={({ pressed }) => [styles.sectionRow, pressed && { backgroundColor: withAlpha(colours.surface2, 0.4) }]}
    >
      {side ? <SideTag side={side} style={styles.sideTagInRow} /> : null}
      <AppText variant="xs" style={styles.fill}>
        <AppText variant="xs" tone="muted">
          {label}
        </AppText>
        <AppText variant="xs" tone="muted">
          {" — "}
        </AppText>
        {section.what}
        {section.owner ? (
          <AppText variant="xs" tone="muted">
            {` · ${section.owner}`}
          </AppText>
        ) : null}
      </AppText>
    </Pressable>
  );
}

/** الموكّل / الخصم / محايد — a section's side, as a small tinted pill. */
export function SideTag({
  side,
  style,
}: {
  side: NonNullable<AngleSectionRef["side"]>;
  style?: StyleProp<ViewStyle>;
}) {
  const { colours } = useTheme();
  const tag = angleSideColours(colours, side);
  return (
    <View style={[styles.sideTag, { backgroundColor: tag.bg }, style]}>
      <AppText variant="xs" weight={500} style={{ color: tag.fg }}>
        {ANGLE_SIDE_LABELS[side]}
      </AppText>
    </View>
  );
}

const styles = StyleSheet.create({
  ring: { borderWidth: 2, marginHorizontal: -2 },
  card: { borderWidth: 1, borderStartWidth: 4, paddingHorizontal: 12, paddingVertical: 10 },
  chips: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 6 },
  pill: { borderRadius: 9999, paddingHorizontal: 8 },
  outlined: { borderWidth: 1 },
  ocr: { flexDirection: "row", alignItems: "center", gap: 4 },
  showOnMap: {
    marginStart: "auto",
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 6,
    paddingVertical: 6,
  },
  title: { marginTop: 8 },
  argument: { marginTop: 4 },
  question: { marginTop: 8, paddingHorizontal: 10, paddingVertical: 6 },
  weakness: { marginTop: 8 },
  sectionList: { marginTop: 10 },
  sectionListTitle: { marginBottom: 4 },
  sectionRows: { borderWidth: 1, overflow: "hidden" },
  sectionRow: { flexDirection: "row", alignItems: "flex-start", gap: 8, paddingHorizontal: 10, paddingVertical: 8 },
  sideTagInRow: { marginTop: 1 },
  sideTag: { borderRadius: 9999, paddingHorizontal: 6 },
  fill: { flex: 1 },
  showAll: { alignSelf: "flex-start", marginTop: 4, paddingHorizontal: 4 },
});
