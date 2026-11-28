import { StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { ApiError } from "@/api/errors";
import { AppText } from "@/components/AppText";
import { ActionChip } from "@/components/artifact/ActionChip";
import { Icon } from "@/components/Icon";
import { FILES_COPY } from "@/files/copy";
import { useLibraryFile } from "@/files/use-files";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { FileViewer } from "./FileViewer";
import { SkeletonBox } from "./parts";

/**
 * `/files/{id}` — one file of «الملفات» as a page (web LibraryFilePage): the
 * same `FileViewer` the pane uses, here with the type tile in its header. The
 * stack header («الملفات» + back) is the web's back link to /files.
 */
export function LibraryFileScreen({ itemId }: { itemId: string }) {
  const { colours, radius } = useTheme();
  const insets = useSafeAreaInsets();
  const { data, isPending, error, refetch, isRefetching } = useLibraryFile(itemId);
  const notFound = error instanceof ApiError && error.kind === "http" && error.status === 404;

  let body;
  if (isPending) {
    body = (
      <View style={styles.skeleton} accessibilityElementsHidden importantForAccessibility="no-hide-descendants" testID="file-loading">
        <View style={styles.skeletonHead}>
          <View style={styles.skeletonTile}>
            <SkeletonBox height={48} radius={radius.xl} alpha={1} />
          </View>
          <View style={styles.flex}>
            <SkeletonBox height={28} radius={radius.sm} alpha={1} />
          </View>
        </View>
        <View style={styles.skeletonMeta}>
          <SkeletonBox height={16} radius={radius.sm} alpha={0.7} />
        </View>
        <SkeletonBox height={36} radius={radius.sm} alpha={0.6} />
        <SkeletonBox height={128} radius={radius.default} alpha={0.5} />
        {Array.from({ length: 6 }).map((_, i) => (
          <SkeletonBox key={i} height={40} radius={radius.sm} />
        ))}
      </View>
    );
  } else if (error || !data) {
    body = (
      <View style={styles.centre} testID="file-error">
        <Icon name="warning" size={36} colour={withAlpha(colours.textMuted, 0.6)} />
        <AppText variant="sm" tone="muted" align="center">
          {notFound ? FILES_COPY.fileNotFound : FILES_COPY.fileLoadError}
        </AppText>
        {notFound ? null : <ActionChip label={FILES_COPY.retry} variant="ghost" onPress={() => void refetch()} disabled={isRefetching} />}
      </View>
    );
  } else {
    body = <FileViewer file={data} variant="page" bottomInset={insets.bottom} />;
  }

  return <View style={[styles.root, { backgroundColor: colours.canvas }]}>{body}</View>;
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
  flex: { flex: 1 },
  centre: { flex: 1, alignItems: "center", justifyContent: "center", gap: 12, padding: 24 },
  skeleton: { paddingHorizontal: 16, paddingTop: 8, gap: 12 },
  skeletonHead: { flexDirection: "row", alignItems: "center", gap: 12 },
  skeletonTile: { width: 48 },
  skeletonMeta: { width: 160 },
});
