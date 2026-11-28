import { useCallback, useRef, useState, type ReactNode } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import { ANGLE_CONFIDENCE_LABELS, ANGLE_GAP_LABELS, angleClientKnown, type AngleMap } from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { ANGLES_COPY } from "@/files/copy";
import { useTheme } from "@/theme/ThemeProvider";

import { AngleCard, OcrSuspectPill, SectionList } from "./AngleCard";
import { AngleMapDiagram } from "./AngleMapDiagram";
import { useAngleScroll, type ViewNode } from "./AngleScrollView";
import { AngleSectionSheet } from "./AngleSectionSheet";
import { angleConfidenceColours, angleGapColour } from "./angle-style";
import { clientConfidence, clientOtherDocuments, gapKind } from "./angles-model";

export interface AngleMapViewProps {
  map: AngleMap;
  /** Shown above the map — the stack's per-message heading, the map page's title. */
  heading?: ReactNode;
}

/**
 * One angle map in full (port of the web's AngleMapView): the client's side,
 * the drawn map (a row per angle), every angle as a card, then the gaps and
 * the files left out. Used by «الخيوط» in the pane (stacked, newest first) and
 * by the map page. Tapping a row scrolls to its card, «على الخريطة» on a card
 * back to the map — through the enclosing `AngleScrollView`.
 */
export function AngleMapView({ map, heading }: AngleMapViewProps) {
  const { colours } = useTheme();
  const scroll = useAngleScroll();
  const [selected, setSelected] = useState<number | null>(null);
  const [openRef, setOpenRef] = useState<string | null>(null);
  const mapRef = useRef<ViewNode>(null);
  const cards = useRef(new Map<number, ViewNode>());

  const onCardRef = useCallback((seq: number, node: ViewNode | null) => {
    if (node) cards.current.set(seq, node);
    else cards.current.delete(seq);
  }, []);

  // From a card: highlight its row and bring the map back into view.
  const showOnMap = useCallback(
    (seq: number) => {
      setSelected(seq);
      scroll?.reveal(mapRef.current, true);
    },
    [scroll],
  );

  // From the map: highlight the row and go to the angle's card.
  const showCard = useCallback(
    (seq: number) => {
      setSelected(seq);
      scroll?.reveal(cards.current.get(seq));
    },
    [scroll],
  );

  const multiDocument = map.documents.length > 1;

  return (
    <View style={styles.root}>
      {heading}

      <ClientBox map={map} />

      <View ref={mapRef} collapsable={false}>
        <AngleMapDiagram map={map} selected={selected} onSelect={showCard} onOpenSection={setOpenRef} />
      </View>

      <View accessibilityLabel={ANGLES_COPY.angles} style={styles.cards}>
        <AppText variant="sm" weight={600} accessibilityRole="header">
          {ANGLES_COPY.angles}
          <AppText variant="xs" tone="muted" style={styles.tabular}>
            {`  ${map.angles.length}`}
          </AppText>
        </AppText>
        {map.angles.map((angle) => (
          <AngleCard
            key={`${map.map_id}-${angle.seq}`}
            map={map}
            angle={angle}
            selected={selected === angle.seq}
            multiDocument={multiDocument}
            onShowOnMap={showOnMap}
            onOpenSection={setOpenRef}
            onCardRef={onCardRef}
          />
        ))}
      </View>

      {map.gaps.length > 0 ? <Gaps map={map} multiDocument={multiDocument} onOpenSection={setOpenRef} /> : null}

      {map.left_out.length > 0 ? (
        <View style={[styles.leftOut, { borderColor: colours.border }]}>
          <AppText variant="xs" weight={600} tone="muted">
            {ANGLES_COPY.leftOut}
          </AppText>
          {map.left_out.map((f) => (
            <AppText key={f.item_id} variant="xs" tone="muted">
              {`• ${f.title}`}
            </AppText>
          ))}
        </View>
      ) : null}

      <AngleSectionSheet map={map} sectionRef={openRef} onClose={() => setOpenRef(null)} onSelectAngle={showOnMap} />
    </View>
  );
}

/** «الموكّل: …» with its confidence; how it was told (folded); its name in other documents. */
function ClientBox({ map }: { map: AngleMap }) {
  const { colours, radius } = useTheme();
  const [open, setOpen] = useState(false);
  const { client } = map;
  const known = angleClientKnown(client);
  const confidence = clientConfidence(client.confidence);
  const tint = angleConfidenceColours(colours, confidence);
  const others = clientOtherDocuments(map);

  return (
    <View style={[styles.box, { borderColor: colours.border, backgroundColor: colours.surface1, borderRadius: radius.default }]}>
      {known ? (
        <View style={styles.clientLine}>
          <AppText variant="sm" weight={600}>{`${ANGLES_COPY.client}:`}</AppText>
          <AppText variant="sm">{client.party || client.side}</AppText>
          <View style={[styles.confidence, { borderColor: tint.border, borderRadius: radius.default }]}>
            <AppText variant="xs" style={{ color: tint.fg }}>
              {ANGLE_CONFIDENCE_LABELS[confidence]}
            </AppText>
          </View>
        </View>
      ) : (
        <View style={styles.unknown}>
          <Icon name="warning" size={14} colour={colours.warningFg} style={styles.unknownIcon} />
          <AppText variant="sm" style={[styles.fill, { color: colours.warningFg }]}>
            {ANGLES_COPY.clientUnknown}
          </AppText>
        </View>
      )}

      {others.length > 0 ? (
        <AppText variant="xs" tone="muted" style={styles.others}>
          <AppText variant="xs" weight={600} tone="muted">{`${ANGLES_COPY.inOtherDocuments}: `}</AppText>
          {others.map((d) => d.text).join("، ")}
        </AppText>
      ) : null}

      {client.basis ? (
        <View style={styles.basis}>
          <Pressable
            accessibilityRole="button"
            accessibilityState={{ expanded: open }}
            onPress={() => setOpen((v) => !v)}
            hitSlop={{ top: 8, bottom: 8 }}
            style={({ pressed }) => [styles.basisToggle, pressed && { opacity: 0.6 }]}
          >
            <Icon name={open ? "chevronDown" : "chevronForward"} size={14} colour={colours.textMuted} />
            <AppText variant="xs" tone="muted">
              {ANGLES_COPY.clientBasis}
            </AppText>
          </Pressable>
          {open ? (
            <AppText variant="xs" tone="muted" style={styles.basisText}>
              {client.basis}
            </AppText>
          ) : null}
        </View>
      ) : null}
    </View>
  );
}

/** «الفجوات» — open by default; each gap's kind, issue and the sections behind it. */
function Gaps({
  map,
  multiDocument,
  onOpenSection,
}: {
  map: AngleMap;
  multiDocument: boolean;
  onOpenSection: (ref: string) => void;
}) {
  const { colours, radius } = useTheme();
  const [open, setOpen] = useState(true);
  return (
    <View style={[styles.box, { borderColor: colours.border, backgroundColor: colours.surface1, borderRadius: radius.default }]}>
      {/* The hint after the title is hidden on a phone (web `max-sm:hidden`). */}
      <Pressable
        accessibilityRole="button"
        accessibilityState={{ expanded: open }}
        onPress={() => setOpen((v) => !v)}
        style={({ pressed }) => [styles.gapsToggle, pressed && { opacity: 0.6 }]}
      >
        <Icon name={open ? "chevronDown" : "chevronForward"} size={16} colour={colours.textMuted} />
        <AppText variant="sm" weight={600}>
          {ANGLES_COPY.gaps}
        </AppText>
        <AppText variant="xs" tone="muted" style={styles.tabular}>
          {map.gaps.length}
        </AppText>
      </Pressable>
      {open ? (
        <View style={styles.gaps}>
          {map.gaps.map((gap, i) => {
            const kind = gapKind(gap.kind);
            return (
              <View key={i}>
                <AppText variant="sm">
                  <AppText variant="xs" weight={700} style={{ color: angleGapColour(colours, kind) }}>
                    {`${ANGLE_GAP_LABELS[kind]}  `}
                  </AppText>
                  {gap.issue}
                </AppText>
                {gap.ocr_suspect ? (
                  <View style={styles.gapOcr}>
                    <OcrSuspectPill />
                  </View>
                ) : null}
                <SectionList map={map} refs={gap.sections} multiDocument={multiDocument} onOpenSection={onOpenSection} />
              </View>
            );
          })}
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { gap: 16 },
  cards: { gap: 12 },
  tabular: { fontVariant: ["tabular-nums"] },
  box: { borderWidth: 1, paddingHorizontal: 12, paddingVertical: 8 },
  clientLine: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", columnGap: 8, rowGap: 4 },
  confidence: { borderWidth: 1, paddingHorizontal: 6 },
  unknown: { flexDirection: "row", alignItems: "flex-start", gap: 6 },
  unknownIcon: { marginTop: 5 },
  fill: { flex: 1 },
  others: { marginTop: 4 },
  basis: { marginTop: 4 },
  basisToggle: { flexDirection: "row", alignItems: "center", alignSelf: "flex-start", gap: 4 },
  basisText: { marginTop: 4 },
  gapsToggle: { flexDirection: "row", alignItems: "center", gap: 6, minHeight: 32 },
  gaps: { marginTop: 8, gap: 12 },
  gapOcr: { flexDirection: "row", marginTop: 4 },
  leftOut: { borderWidth: 1, borderStyle: "dashed", borderRadius: 6, paddingHorizontal: 12, paddingVertical: 8 },
});
