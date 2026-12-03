import { router } from "expo-router";
import { Pressable, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import {
  ANGLE_KIND_LABELS,
  groupAngleMapsByConversation,
  type AngleKind,
  type AngleMap,
  type AngleMapSummary,
} from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { ANGLES_COPY } from "@/files/copy";
import { angleMapHref } from "@/files/hrefs";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { AngleMapView } from "./AngleMapView";
import { AngleScrollView } from "./AngleScrollView";
import { angleKindColours } from "./angle-style";
import { angleMapHeadingText, documentTitlesLine, kindCountsShown } from "./angles-model";
import { SkeletonBlock } from "./SkeletonBlock";
import { useAngleMapSummaries } from "./use-angles";

// «الخيوط» at the front of «الملفات» (owner, 2026-11-24 — angle_map_ui.md rev 3):
// port of the web's components/files/angles/AnglesViews.tsx — the pane's stack
// of a conversation's maps (newest first), the /files list of maps grouped by
// conversation, and the map page's body. The switch is FilesViewSwitch.tsx.

function KindCounts({ kinds }: { kinds: Record<AngleKind, number> }) {
  const { colours } = useTheme();
  return (
    <View style={styles.kinds}>
      {kindCountsShown(kinds).map(({ kind, count }) => {
        const tint = angleKindColours(colours, kind);
        return (
          <View key={kind} style={styles.kind}>
            <View style={[styles.kindDot, { backgroundColor: tint.line }]} />
            <AppText variant="xs" style={{ color: tint.text }}>
              {`${ANGLE_KIND_LABELS[kind]} `}
              <AppText variant="xs" weight={700} style={[styles.tabular, { color: tint.text }]}>
                {count}
              </AppText>
            </AppText>
          </View>
        );
      })}
    </View>
  );
}

export interface AnglesStackProps {
  /** The conversation's maps in list order (newest first); `null` = still loading. */
  maps: (AngleMap | null)[];
  /** Every map failed to load: «تعذّر تحميل الخيوط». */
  error?: boolean;
}

/**
 * The pane's «الخيوط»: the conversation's maps stacked, newest first, each
 * under its message's heading. Its own vertical scroller (`AngleScrollView`,
 * `flex: 1`) — mount it in place of the file list, not inside a ScrollView.
 */
export function AnglesStack({ maps, error = false }: AnglesStackProps) {
  const { colours, radius } = useTheme();
  const insets = useSafeAreaInsets();
  return (
    <AngleScrollView contentStyle={[styles.stack, { paddingBottom: 32 + insets.bottom }]} testID="angles-stack">
      <AppText variant="xs" tone="muted">
        {ANGLES_COPY.intro}
      </AppText>
      {error ? (
        <AppText variant="sm" tone="muted">
          {ANGLES_COPY.loadError}
        </AppText>
      ) : null}
      {maps.map((map, i) =>
        map ? (
          <View key={map.map_id} accessibilityLabel={angleMapHeadingText(map, map.angles.length)}>
            <AngleMapView
              map={map}
              heading={
                <View
                  style={[
                    styles.stackHeading,
                    i > 0 && { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colours.border, paddingTop: 20 },
                  ]}
                >
                  <Icon name="threads" size={16} colour={colours.primary} />
                  <AppText variant="sm" weight={600} accessibilityRole="header" style={styles.fill}>
                    {angleMapHeadingText(map, map.angles.length)}
                  </AppText>
                </View>
              }
            />
          </View>
        ) : (
          <View key={`loading-${i}`} style={styles.loading}>
            <SkeletonBlock width={192} height={20} colour={colours.surface2} radius={radius.default} />
            <SkeletonBlock width="100%" height={160} colour={withAlpha(colours.surface2, 0.6)} radius={radius.default} />
          </View>
        ),
      )}
    </AngleScrollView>
  );
}

export interface AngleMapGroupsProps {
  /** The maps as light rows, newest first. Omitted: read through
   *  `useAngleMapSummaries()` (same query — nothing is fetched twice), and
   *  nothing renders while that list is still loading. */
  maps?: AngleMapSummary[];
  style?: StyleProp<ViewStyle>;
}

/**
 * /files «الخيوط» (the web's `LibraryAnglesList`): every map, grouped by
 * conversation (groups in the order of their newest map), one row per map —
 * its message's date, its files, its angle counts — opening the map's page
 * (`/files/angles/<id>`). A plain view (no scroller of its own): put it in
 * the /files screen's scroll view in place of the file list.
 */
export function AngleMapGroups({ maps, style }: AngleMapGroupsProps) {
  const own = useAngleMapSummaries();
  if (maps === undefined && own.isLoading) return null;
  return <AngleMapGroupsList maps={maps ?? own.maps} style={style} />;
}

function AngleMapGroupsList({ maps, style }: { maps: AngleMapSummary[]; style?: StyleProp<ViewStyle> }) {
  const { colours, radius } = useTheme();

  if (maps.length === 0) {
    return (
      <View style={[styles.empty, style]}>
        <View style={[styles.emptyIcon, { backgroundColor: colours.surface2, borderRadius: radius["2xl"] }]}>
          <Icon name="threads" size={28} colour={colours.textMuted} />
        </View>
        <AppText variant="lg" weight={700} align="center" style={styles.emptyTitle}>
          {ANGLES_COPY.libraryEmptyTitle}
        </AppText>
        <AppText variant="sm" tone="muted" align="center">
          {ANGLES_COPY.libraryEmptyHint}
        </AppText>
      </View>
    );
  }

  const groups = groupAngleMapsByConversation(maps);
  return (
    <View style={[styles.groups, style]}>
      <AppText variant="xs" tone="muted">
        {ANGLES_COPY.intro}
      </AppText>
      {groups.map((g) => (
        <View key={g.conversation_id ?? "none"} accessibilityLabel={g.conversation_title || ANGLES_COPY.noConversation}>
          <View style={styles.groupHeading}>
            <Icon name="conversations" size={16} colour={colours.textMuted} />
            <AppText variant="sm" weight={600} numberOfLines={1} accessibilityRole="header" style={styles.fill}>
              {g.conversation_title || ANGLES_COPY.noConversation}
            </AppText>
          </View>
          <View style={styles.rows}>
            {g.maps.map((m) => {
              const heading = angleMapHeadingText(m, m.angle_count);
              const titles = documentTitlesLine(m);
              return (
                <Pressable
                  key={m.map_id}
                  accessibilityRole="button"
                  accessibilityLabel={titles ? `${heading} — ${titles}` : heading}
                  onPress={() => router.push(angleMapHref(m.map_id))}
                  style={({ pressed }) => [
                    styles.row,
                    {
                      borderRadius: radius.xl,
                      borderColor: pressed ? withAlpha(colours.primary, 0.4) : colours.border,
                      backgroundColor: pressed ? colours.surface2 : colours.surface1,
                    },
                  ]}
                  testID={`angle-map-row-${m.map_id}`}
                >
                  <View style={styles.fill}>
                    <AppText variant="sm" weight={500}>
                      {heading}
                    </AppText>
                    {titles ? (
                      <AppText variant="xs" tone="muted" numberOfLines={1} style={styles.rowTitles}>
                        {titles}
                      </AppText>
                    ) : null}
                    <View style={styles.rowKinds}>
                      <KindCounts kinds={m.kinds} />
                    </View>
                  </View>
                  <Icon name="chevronForward" size={16} colour={colours.textMuted} />
                </Pressable>
              );
            })}
          </View>
        </View>
      ))}
    </View>
  );
}

/** The map page's body: title (its conversation), heading, «افتح المحادثة», the map. */
export function AngleMapPageBody({ map }: { map: AngleMap }) {
  const conversationId = map.conversation_id;
  return (
    <AngleMapView
      map={map}
      heading={
        <View style={styles.pageHeader}>
          <AppText variant="lg" weight={700} accessibilityRole="header">
            {map.conversation_title || ANGLES_COPY.noConversation}
          </AppText>
          <View style={styles.pageMeta}>
            <AppText variant="sm" tone="muted">
              {angleMapHeadingText(map, map.angles.length)}
            </AppText>
            {conversationId ? (
              <Pressable
                accessibilityRole="link"
                onPress={() => router.push({ pathname: "/c/[id]", params: { id: conversationId } })}
                hitSlop={{ top: 10, bottom: 10 }}
                style={({ pressed }) => pressed && styles.pressed}
                testID="angle-map-open-conversation"
              >
                <AppText variant="sm" tone="link">
                  {ANGLES_COPY.openConversation}
                </AppText>
              </Pressable>
            ) : null}
          </View>
          <AppText variant="xs" tone="muted" style={styles.pageIntro}>
            {ANGLES_COPY.intro}
          </AppText>
        </View>
      }
    />
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  pressed: { opacity: 0.6 },
  tabular: { fontVariant: ["tabular-nums"] },
  kinds: { flexDirection: "row", flexWrap: "wrap", columnGap: 10, rowGap: 2 },
  kind: { flexDirection: "row", alignItems: "center", gap: 4 },
  kindDot: { width: 6, height: 6, borderRadius: 3 },
  stack: { paddingHorizontal: 12, paddingTop: 12, gap: 24 },
  stackHeading: { flexDirection: "row", alignItems: "center", gap: 8 },
  loading: { gap: 8 },
  empty: { alignItems: "center", justifyContent: "center", paddingHorizontal: 16, paddingVertical: 64 },
  emptyIcon: { width: 64, height: 64, alignItems: "center", justifyContent: "center", marginBottom: 20 },
  emptyTitle: { marginBottom: 8 },
  groups: { gap: 28 },
  groupHeading: { flexDirection: "row", alignItems: "center", gap: 8, marginBottom: 10 },
  rows: { gap: 8 },
  row: { flexDirection: "row", alignItems: "center", gap: 12, borderWidth: 1, paddingHorizontal: 16, paddingVertical: 12 },
  rowTitles: { marginTop: 2 },
  rowKinds: { marginTop: 4 },
  pageHeader: { gap: 4 },
  pageMeta: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", columnGap: 12, rowGap: 4 },
  pageIntro: { paddingTop: 4 },
});
