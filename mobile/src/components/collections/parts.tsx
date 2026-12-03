import type { ReactNode } from "react";
import { ActivityIndicator, Pressable, StyleSheet, TextInput, View } from "react-native";

import { AppText } from "@/components/AppText";
import { Icon, type IconName } from "@/components/Icon";
import { SEARCH_COPY, showMinLengthHint } from "@/hooks/search-model";
import { withAlpha } from "@/theme/alpha";
import { fontFamilyFor } from "@/theme/fonts";
import { useTheme } from "@/theme/ThemeProvider";
import { MAX_FONT_SCALE, typeVariants } from "@/theme/typography";

// Pieces «قوالبي» and «مدوناتي» share (web MyTemplatesGrid / MyBlogsGrid —
// one component family: header, search box, empty states, card pills).

/** The page head under the stack header: the tinted icon tile, the subtitle,
 *  and the page's one action at the end (web `ms-auto` outline button). */
export function CollectionHeader({
  icon,
  subtitle,
  actionLabel,
  actionIcon = "plus",
  onAction,
  actionTestID,
}: {
  icon: IconName;
  subtitle: string;
  actionLabel: string;
  actionIcon?: IconName;
  onAction: () => void;
  actionTestID?: string;
}) {
  const { colours, radius } = useTheme();
  return (
    <View style={styles.header}>
      <View style={[styles.headerTile, { backgroundColor: withAlpha(colours.primary, 0.1), borderRadius: radius.xl }]}>
        <Icon name={icon} size={20} colour={colours.primary} />
      </View>
      <AppText variant="sm" tone="muted" style={styles.flex}>
        {subtitle}
      </AppText>
      <Pressable
        testID={actionTestID}
        accessibilityRole="button"
        accessibilityLabel={actionLabel}
        onPress={onAction}
        style={({ pressed }) => [
          styles.headerAction,
          { borderColor: colours.border, borderRadius: radius.default, backgroundColor: pressed ? colours.surface2 : colours.surface1 },
        ]}
      >
        <Icon name={actionIcon} size={16} colour={colours.textPrimary} />
        <AppText variant="sm" weight={500}>
          {actionLabel}
        </AppText>
      </Pressable>
    </View>
  );
}

/** The live search box (web SearchBar on a private surface): «×» clears, a
 *  spinner while a search is in flight, «اكتب 3 أحرف…» under 1–2 characters. */
export function CollectionSearchBox({
  value,
  onChange,
  placeholder,
  accessibilityLabel,
  pending,
  testID,
}: {
  value: string;
  onChange: (next: string) => void;
  placeholder: string;
  accessibilityLabel: string;
  pending: boolean;
  testID?: string;
}) {
  const { colours, radius } = useTheme();
  return (
    <View style={styles.searchWrap}>
      <View style={[styles.search, { backgroundColor: colours.surface2, borderRadius: radius.xl }]}>
        <Icon name="search" size={18} colour={colours.textMuted} />
        <TextInput
          testID={testID}
          value={value}
          onChangeText={onChange}
          placeholder={placeholder}
          placeholderTextColor={colours.textSubtle}
          returnKeyType="search"
          autoCorrect={false}
          accessibilityLabel={accessibilityLabel}
          maxFontSizeMultiplier={MAX_FONT_SCALE}
          style={[styles.searchInput, typeVariants.base, { fontFamily: fontFamilyFor[400], color: colours.textPrimary }]}
        />
        {pending ? <ActivityIndicator size="small" color={colours.textMuted} /> : null}
        {value ? (
          <Pressable accessibilityRole="button" accessibilityLabel={SEARCH_COPY.clear} hitSlop={10} onPress={() => onChange("")}>
            <Icon name="close" size={16} colour={colours.textMuted} />
          </Pressable>
        ) : null}
      </View>
      {showMinLengthHint(value) ? (
        <AppText variant="xs" tone="muted" accessibilityLiveRegion="polite">
          {SEARCH_COPY.minLengthHint}
        </AppText>
      ) : null}
    </View>
  );
}

/** «لا توجد نتائج» / «جرّب كلمات بحث أخرى» — web SearchEmptyState. */
export function CollectionSearchEmpty({ testID }: { testID?: string }) {
  const { colours } = useTheme();
  return (
    <View style={styles.searchEmpty} testID={testID}>
      <Icon name="search" size={40} colour={withAlpha(colours.textMuted, 0.4)} />
      <AppText variant="sm" weight={500} tone="muted" align="center">
        {SEARCH_COPY.emptyTitle}
      </AppText>
      <AppText variant="xs" align="center" style={{ color: withAlpha(colours.textMuted, 0.7) }}>
        {SEARCH_COPY.emptyHint}
      </AppText>
    </View>
  );
}

/** The collection's own empty state: the muted tile, the title, the hint. */
export function CollectionEmpty({ icon, title, hint, testID }: { icon: IconName; title: string; hint: string; testID?: string }) {
  const { colours, radius } = useTheme();
  return (
    <View style={styles.state} testID={testID}>
      <View style={[styles.emptyTile, { backgroundColor: colours.surface2, borderRadius: radius["2xl"] }]}>
        <Icon name={icon} size={28} colour={colours.textMuted} />
      </View>
      <AppText variant="lg" weight={700} align="center">
        {title}
      </AppText>
      <AppText variant="sm" tone="muted" align="center">
        {hint}
      </AppText>
    </View>
  );
}

/** A muted centred line (the list's load error). */
export function CollectionNotice({ text, testID }: { text: string; testID?: string }) {
  return (
    <View style={styles.state} testID={testID}>
      <AppText variant="sm" tone="muted" align="center">
        {text}
      </AppText>
    </View>
  );
}

export function CollectionLoading() {
  const { colours } = useTheme();
  return (
    <View style={styles.loading}>
      <ActivityIndicator color={colours.textMuted} />
    </View>
  );
}

export type PillTone = "primary" | "accent" | "outline";

/** A card's small metadata pill (web `rounded-full … text-[10px]`):
 *  `primary` = the kind («قالب», «مدونة»), `accent` = «من ريحان» / «مستوردة»,
 *  `outline` = the scope («قالب عام» / «قالب خاص»). */
export function Pill({ label, tone }: { label: string; tone: PillTone }) {
  const { colours } = useTheme();
  const look =
    tone === "primary"
      ? { backgroundColor: withAlpha(colours.primary, 0.1), borderColor: "transparent", color: colours.primary }
      : tone === "accent"
        ? { backgroundColor: colours.pillBg, borderColor: "transparent", color: colours.pillFg }
        : { backgroundColor: withAlpha(colours.surface2, 0.5), borderColor: colours.border, color: colours.textMuted };
  return (
    <View style={[styles.pill, { backgroundColor: look.backgroundColor, borderColor: look.borderColor }]}>
      <AppText variant="xs" weight={500} style={{ color: look.color }}>
        {label}
      </AppText>
    </View>
  );
}

/** The card surface (web `rounded-xl border bg-card p-4 shadow-sm`). */
export function CardFrame({ children, onPress, accessibilityLabel, testID }: { children: ReactNode; onPress: () => void; accessibilityLabel: string; testID?: string }) {
  const { colours, radius } = useTheme();
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      onPress={onPress}
      style={({ pressed }) => [
        styles.card,
        {
          backgroundColor: colours.surface1,
          borderColor: pressed ? withAlpha(colours.primary, 0.3) : colours.border,
          borderRadius: radius.xl,
        },
      ]}
    >
      {children}
    </Pressable>
  );
}

export const collectionStyles = StyleSheet.create({
  pills: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 8, marginBottom: 8 },
  cardGap: { marginBottom: 12 },
});

const styles = StyleSheet.create({
  flex: { flex: 1, minWidth: 0 },
  header: { flexDirection: "row", alignItems: "center", gap: 12, marginBottom: 20 },
  headerTile: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  headerAction: { flexDirection: "row", alignItems: "center", gap: 6, minHeight: 40, paddingHorizontal: 12, borderWidth: 1 },
  searchWrap: { gap: 6, marginBottom: 20 },
  search: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 12, minHeight: 44 },
  searchInput: { flex: 1, paddingVertical: 8, textAlign: "right", writingDirection: "rtl" },
  searchEmpty: { alignItems: "center", gap: 12, paddingVertical: 64 },
  state: { alignItems: "center", gap: 8, paddingVertical: 64, paddingHorizontal: 16 },
  emptyTile: { width: 64, height: 64, alignItems: "center", justifyContent: "center", marginBottom: 12 },
  loading: { height: 160, alignItems: "center", justifyContent: "center" },
  pill: { borderWidth: 1, borderRadius: 999, paddingHorizontal: 8, paddingVertical: 1 },
  card: { borderWidth: 1, padding: 16 },
});
