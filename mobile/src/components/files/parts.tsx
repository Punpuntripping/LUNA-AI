import { Pressable, StyleSheet, TextInput, View, type StyleProp, type ViewStyle } from "react-native";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { withAlpha } from "@/theme/alpha";
import { fontFamilyFor } from "@/theme/fonts";
import { useTheme } from "@/theme/ThemeProvider";
import { typeVariants } from "@/theme/typography";

import { FILES_UI_COPY } from "./ui-copy";

// Small pieces the «الملفات» screens share (web: the inline JSX of FilesPage,
// FileDocCard, FileCard, FileViewer, FileSections).

/** «3 صفحات · أمس» — pages and date, each only when known (web meta line).
 *  Digits are Latin (contracts formatters). */
export function FileMetaLine({ pages, date, style }: { pages: string; date: string; style?: StyleProp<ViewStyle> }) {
  if (!pages && !date) return null;
  return (
    <View style={[styles.meta, style]}>
      {pages ? (
        <AppText variant="xs" tone="muted" numberOfLines={1}>
          {pages}
        </AppText>
      ) : null}
      {pages && date ? (
        <AppText variant="xs" tone="muted" importantForAccessibility="no" accessibilityElementsHidden>
          ·
        </AppText>
      ) : null}
      {date ? (
        <AppText variant="xs" tone="muted" numberOfLines={1}>
          {date}
        </AppText>
      ) : null}
    </View>
  );
}

/**
 * A dashed rule (web `border-t border-dashed`). A single dashed side is
 * unreliable on Android, so a dashed box twice the line's height is clipped to
 * its top edge.
 */
export function DashedRule({ colour }: { colour: string }) {
  return (
    <View style={styles.dashClip} importantForAccessibility="no">
      <View style={[styles.dashBox, { borderColor: colour }]} />
    </View>
  );
}

/** A placeholder block while a list loads (web `animate-pulse` boxes). */
export function SkeletonBox({ height, radius, alpha = 0.4 }: { height: number; radius: number; alpha?: number }) {
  const { colours } = useTheme();
  return <View style={{ height, borderRadius: radius, backgroundColor: withAlpha(colours.surface2, alpha) }} />;
}

/** A filter chip with its count — /files type chips and the owner filter over
 *  the sections (the web uses the same chip for both; `size` = their sizes). */
export function FilterChip({
  label,
  count,
  active,
  onPress,
  size = "sm",
  testID,
}: {
  label: string;
  count: number;
  active: boolean;
  onPress: () => void;
  size?: "sm" | "xs";
  testID?: string;
}) {
  const { colours } = useTheme();
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityState={{ selected: active }}
      accessibilityLabel={`${label} (${count})`}
      onPress={onPress}
      style={({ pressed }) => [
        styles.chip,
        size === "xs" ? styles.chipXs : styles.chipSm,
        {
          borderColor: active ? withAlpha(colours.primary, 0.6) : "transparent",
          backgroundColor: active ? withAlpha(colours.primary, 0.05) : pressed ? withAlpha(colours.surface2, 0.5) : "transparent",
        },
      ]}
    >
      <AppText variant={size} weight={500} tone={active ? "primary" : "muted"} numberOfLines={1}>
        {label}
      </AppText>
      <AppText variant="xs" weight={500} style={{ color: active ? colours.primary : withAlpha(colours.textMuted, 0.8) }}>
        {String(count)}
      </AppText>
    </Pressable>
  );
}

/** The /files search box (web SearchBar on «الملفات»: placeholder, label,
 *  «×» to clear; filtered on the client, no minimum length). */
export function FilesSearchBox({ value, onChange }: { value: string; onChange: (next: string) => void }) {
  const { colours, radius } = useTheme();
  return (
    <View style={[styles.search, { backgroundColor: colours.surface2, borderRadius: radius.xl }]}>
      <Icon name="search" size={18} colour={colours.textMuted} />
      <TextInput
        testID="files-search"
        value={value}
        onChangeText={onChange}
        placeholder={FILES_UI_COPY.searchPlaceholder}
        placeholderTextColor={colours.textSubtle}
        returnKeyType="search"
        autoCorrect={false}
        accessibilityLabel={FILES_UI_COPY.searchA11y}
        style={[styles.searchInput, typeVariants.base, { fontFamily: fontFamilyFor[400], color: colours.textPrimary }]}
      />
      {value ? (
        <Pressable accessibilityRole="button" accessibilityLabel={FILES_UI_COPY.searchClear} hitSlop={10} onPress={() => onChange("")}>
          <Icon name="close" size={16} colour={colours.textMuted} />
        </Pressable>
      ) : null}
    </View>
  );
}

/** «لا توجد نتائج» / «جرّب كلمات بحث أخرى» — web SearchEmptyState. */
export function SearchEmptyState() {
  const { colours } = useTheme();
  return (
    <View style={styles.searchEmpty} testID="files-search-empty">
      <Icon name="search" size={40} colour={withAlpha(colours.textMuted, 0.4)} />
      <AppText variant="sm" weight={500} tone="muted" align="center">
        {FILES_UI_COPY.searchEmptyTitle}
      </AppText>
      <AppText variant="xs" align="center" style={{ color: withAlpha(colours.textMuted, 0.7) }}>
        {FILES_UI_COPY.searchEmptyHint}
      </AppText>
    </View>
  );
}

const styles = StyleSheet.create({
  meta: { flexDirection: "row", alignItems: "center", flexWrap: "wrap", columnGap: 6, rowGap: 2 },
  dashClip: { height: 1, overflow: "hidden" },
  dashBox: { height: 2, borderWidth: 1, borderStyle: "dashed" },
  chip: { flexDirection: "row", alignItems: "center", gap: 6, borderWidth: 1, borderRadius: 999, flexShrink: 0 },
  chipSm: { paddingHorizontal: 12, minHeight: 36 },
  chipXs: { paddingHorizontal: 10, minHeight: 32 },
  search: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 12, minHeight: 44 },
  searchInput: { flex: 1, paddingVertical: 8, textAlign: "right", writingDirection: "rtl" },
  searchEmpty: { alignItems: "center", justifyContent: "center", gap: 12, paddingVertical: 64 },
});
