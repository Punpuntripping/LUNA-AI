import { Redirect } from "expo-router";
import { StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { ANGLES_COPY } from "@/files/copy";
import { useAngleMap, useFilesStatus } from "@/files/use-files";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { AngleScrollView } from "./AngleScrollView";
import { AngleMapPageBody } from "./AnglesViews";
import { SkeletonBlock } from "./SkeletonBlock";

/**
 * `/files/angles/<mapId>` — one angle map as a page, opened from «الخيوط» on
 * /files (port of the web's AngleMapPage + FilesFeatureGate). The stack
 * header «الخيوط» carries «رجوع» (the web's «الملفات» back link). Nothing
 * renders until `/files/status` answers; «الملفات» off for this user → home
 * (the web's not-found); «الخيوط» off, or a map that no longer opens →
 * «هذه الخيوط لم تعد محدّثة …».
 */
export function AngleMapScreen({ mapId }: { mapId: string }) {
  const { colours, radius } = useTheme();
  const insets = useSafeAreaInsets();
  const { enabled, angleMaps, settled } = useFilesStatus();
  const { data, isLoading, isError } = useAngleMap(mapId);

  if (settled && !enabled) return <Redirect href="/" />;
  const loading = !settled || (angleMaps && isLoading);

  return (
    <View style={[styles.root, { backgroundColor: colours.canvas }]}>
      {loading ? (
        <View style={styles.page}>
          <SkeletonBlock width="66%" height={28} colour={colours.surface2} radius={radius.default} />
          <SkeletonBlock width={192} height={16} colour={withAlpha(colours.surface2, 0.7)} radius={radius.default} marginTop={12} />
          <SkeletonBlock width="100%" height={192} colour={withAlpha(colours.surface2, 0.5)} radius={radius.default} marginTop={28} />
        </View>
      ) : !angleMaps || isError || !data ? (
        <View style={styles.gone}>
          <Icon name="threads" size={36} colour={withAlpha(colours.textMuted, 0.6)} />
          <AppText variant="sm" tone="muted" align="center">
            {ANGLES_COPY.mapGone}
          </AppText>
        </View>
      ) : (
        <AngleScrollView contentStyle={[styles.page, { paddingBottom: 24 + insets.bottom }]} testID="angle-map-page">
          <AngleMapPageBody map={data} />
        </AngleScrollView>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
  page: { paddingHorizontal: 16, paddingTop: 24, paddingBottom: 24 },
  gone: { flex: 1, alignItems: "center", justifyContent: "center", gap: 12, paddingHorizontal: 24, paddingVertical: 64 },
});
