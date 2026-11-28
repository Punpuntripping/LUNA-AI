import { memo } from "react";
import { Pressable, ScrollView, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import {
  formatSectionPages,
  sectionBroughtBy,
  sectionOwnerLabel,
  type FileSection,
  type SectionOwnerGroup,
} from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { Markdown } from "@/components/markdown/Markdown";
import { FILES_COPY } from "@/files/copy";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { ownerTagStyle, tintColour } from "./file-type-style";
import { sectionTitle, type SectionListRow } from "./files-model";
import { FilterChip } from "./parts";
import { PinnedTexts } from "./PinnedTexts";

// A file read as an outline (web FileSections, plan §3.3): «الأقسام (n)» with
// «توسيع الكل» / «طيّ الكل», the owner filter (seg-v5.2) when the file has
// sections from two or more owner classes, then per document a boxed list —
// one row per section in document order, titled by `what`, «ص 3–5» when it has
// pages; rows start closed and open to the section's ORIGINAL text, exactly as
// stored, with its «الإحالات». The host (FileViewer) puts the rows in one
// virtualised list (`sectionListRows`), so a 318-section file mounts only
// what is on screen, opened or not.

/** «الأقسام n» + «توسيع الكل» / «طيّ الكل» (more than one section shown). */
export function SectionsHeading({
  count,
  allExpanded,
  onToggleAll,
}: {
  count: number;
  allExpanded: boolean;
  onToggleAll: () => void;
}) {
  const { colours } = useTheme();
  const label = allExpanded ? FILES_COPY.collapseAll : FILES_COPY.expandAll;
  return (
    <View style={styles.heading}>
      <View style={styles.headingTitle} accessibilityRole="header">
        <AppText variant="sm" weight={600}>
          {FILES_COPY.sections}
        </AppText>
        <AppText variant="xs" tone="muted">
          {String(count)}
        </AppText>
      </View>
      {count > 1 ? (
        <Pressable
          testID="file-sections-toggle-all"
          accessibilityRole="button"
          accessibilityLabel={label}
          onPress={onToggleAll}
          hitSlop={4}
          style={({ pressed }) => [styles.toggleAll, { opacity: pressed ? 0.6 : 1 }]}
        >
          <Icon name={allExpanded ? "collapseAll" : "expandAll"} size={14} colour={colours.textMuted} />
          <AppText variant="xs" tone="muted">
            {label}
          </AppText>
        </Pressable>
      ) : null}
    </View>
  );
}

/** The owner filter — «الكل» + one chip per owner class (same chip as /files). */
export function OwnerFilter({
  groups,
  total,
  active,
  onChange,
}: {
  groups: readonly SectionOwnerGroup[];
  total: number;
  active: string | null;
  onChange: (key: string | null) => void;
}) {
  if (groups.length === 0) return null;
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      accessibilityLabel={FILES_COPY.ownerFilterLabel}
      style={styles.ownerRow}
      contentContainerStyle={styles.ownerChips}
    >
      <FilterChip label={FILES_COPY.allChip} count={total} active={active === null} onPress={() => onChange(null)} size="xs" />
      {groups.map((g) => (
        <FilterChip key={g.key} label={g.label} count={g.count} active={active === g.key} onPress={() => onChange(g.key)} size="xs" />
      ))}
    </ScrollView>
  );
}

/** One row of the outline list: a document heading, a section header, a block
 *  of an open section's text, or its «الإحالات». */
export const SectionListItem = memo(function SectionListItem({
  row,
  onToggle,
}: {
  row: SectionListRow;
  onToggle: (seq: number) => void;
}) {
  const { colours, radius } = useTheme();
  const line = withAlpha(colours.border, 0.6);

  if (row.type === "doc") {
    return (
      <View style={[styles.doc, row.runGap && styles.runGap]} accessibilityRole="header">
        <Icon name="documents" size={14} colour={colours.textMuted} />
        <AppText variant="xs" weight={600} tone="muted" numberOfLines={1} style={styles.shrink}>
          {row.heading}
        </AppText>
      </View>
    );
  }

  // The box around a document's sections: side borders on every row, the top
  // edge on its first, the bottom edge on its last.
  const box = (start: boolean, end: boolean) => ({
    borderColor: line,
    borderStartWidth: StyleSheet.hairlineWidth,
    borderEndWidth: StyleSheet.hairlineWidth,
    borderTopWidth: start ? StyleSheet.hairlineWidth : 0,
    borderBottomWidth: end ? StyleSheet.hairlineWidth : 0,
    borderTopStartRadius: start ? radius.default : 0,
    borderTopEndRadius: start ? radius.default : 0,
    borderBottomStartRadius: end ? radius.default : 0,
    borderBottomEndRadius: end ? radius.default : 0,
  });

  if (row.type === "head") {
    return (
      <View style={[styles.boxRow, row.runGap && styles.runGap]}>
        <SectionHead
          section={row.section}
          expanded={row.expanded}
          onToggle={onToggle}
          style={[
            box(row.boxStart, row.boxEnd),
            {
              backgroundColor: row.expanded ? withAlpha(colours.surface2, 0.3) : colours.surface1,
              // divide-y: a rule above every header but the box's first.
              borderTopWidth: StyleSheet.hairlineWidth,
              borderTopColor: line,
            },
          ]}
        />
      </View>
    );
  }

  const panel = [
    box(false, row.boxEnd),
    styles.panel,
    { backgroundColor: withAlpha(colours.surface2, 0.2) },
    row.bodyStart && { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: line, paddingTop: 12 },
  ];

  if (row.type === "pins") {
    return (
      <View style={styles.boxRow}>
        <View style={[panel, styles.panelEnd]}>
          <PinnedTexts pins={row.pins} />
        </View>
      </View>
    );
  }

  return (
    <View style={styles.boxRow}>
      <View style={[panel, row.bodyEnd ? styles.panelEnd : styles.chunkGap]}>
        {row.text === null ? (
          <AppText variant="sm" tone="muted">
            {FILES_COPY.emptySection}
          </AppText>
        ) : (
          <Markdown content={row.text} variant="reader" />
        )}
      </View>
    </View>
  );
});

function SectionHead({
  section,
  expanded,
  onToggle,
  style,
}: {
  section: FileSection;
  expanded: boolean;
  onToggle: (seq: number) => void;
  style: StyleProp<ViewStyle>;
}) {
  const { colours } = useTheme();
  const pages = formatSectionPages(section.page_from, section.page_to);
  const title = sectionTitle(section);
  const owner = sectionOwnerLabel(section);
  const broughtBy = sectionBroughtBy(section);
  const tag = ownerTagStyle(section.owner_class);

  return (
    <Pressable
      testID={`file-section-${section.seq}`}
      accessibilityRole="button"
      accessibilityState={{ expanded }}
      accessibilityLabel={[title, owner, pages].filter(Boolean).join("، ")}
      onPress={() => onToggle(section.seq)}
      style={({ pressed }) => [styles.head, style, pressed && { backgroundColor: withAlpha(colours.surface2, 0.4) }]}
    >
      <Icon name={expanded ? "chevronDown" : "chevronForward"} size={14} colour={colours.textMuted} style={styles.chevron} />
      <View style={styles.headBody}>
        <AppText variant="sm">{title}</AppText>
        {owner || broughtBy ? (
          <View style={styles.ownerLine}>
            {owner ? (
              <View
                style={[
                  styles.ownerTag,
                  {
                    backgroundColor: tintColour(colours, tag.bg),
                    borderWidth: tag.border ? StyleSheet.hairlineWidth : 0,
                    borderColor: tag.border ? tintColour(colours, tag.border) : "transparent",
                  },
                ]}
              >
                <AppText variant="xs" weight={500} numberOfLines={1} style={{ color: tintColour(colours, tag.fg) }}>
                  {owner}
                </AppText>
              </View>
            ) : null}
            {broughtBy ? (
              <AppText variant="xs" tone="muted">
                {`${FILES_COPY.broughtBy}: ${broughtBy}`}
              </AppText>
            ) : null}
          </View>
        ) : null}
      </View>
      {section.is_metadata ? (
        <View style={[styles.metaTag, { borderColor: withAlpha(colours.border, 0.7), backgroundColor: withAlpha(colours.surface2, 0.5) }]}>
          <AppText variant="xs" tone="muted">
            {FILES_COPY.metadataTag}
          </AppText>
        </View>
      ) : null}
      {pages ? (
        <AppText variant="xs" tone="muted" style={styles.pages}>
          {pages}
        </AppText>
      ) : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  heading: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 8, marginTop: 24, marginBottom: 8 },
  headingTitle: { flexDirection: "row", alignItems: "baseline", gap: 6 },
  toggleAll: { flexDirection: "row", alignItems: "center", gap: 6, minHeight: 36, paddingHorizontal: 8 },
  ownerRow: { marginHorizontal: -4, marginBottom: 10 },
  ownerChips: { gap: 4, paddingHorizontal: 4, paddingBottom: 4 },
  shrink: { flexShrink: 1 },
  doc: { flexDirection: "row", alignItems: "center", gap: 6, marginBottom: 6, paddingHorizontal: 16 },
  runGap: { marginTop: 16 },
  boxRow: { paddingHorizontal: 16 },
  head: { flexDirection: "row", alignItems: "flex-start", gap: 8, paddingHorizontal: 12, paddingVertical: 12, overflow: "hidden" },
  chevron: { marginTop: 5 },
  headBody: { flex: 1, minWidth: 0 },
  ownerLine: { flexDirection: "row", alignItems: "center", flexWrap: "wrap", columnGap: 8, rowGap: 4, marginTop: 2 },
  ownerTag: { maxWidth: "100%", borderRadius: 999, paddingHorizontal: 8, paddingVertical: 1 },
  metaTag: { marginTop: 2, borderWidth: StyleSheet.hairlineWidth, borderRadius: 999, paddingHorizontal: 8, paddingVertical: 1 },
  pages: { marginTop: 2 },
  panel: { paddingHorizontal: 16, overflow: "hidden" },
  panelEnd: { paddingBottom: 12 },
  chunkGap: { paddingBottom: 8 },
});
