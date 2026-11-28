import { memo } from "react";
import { ActivityIndicator, Pressable, StyleSheet, View } from "react-native";

import { FILE_STATUS_COPY, formatFileDate, formatPageCount, type FileCardModel } from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon, type IconName } from "@/components/Icon";
import { WiBadge } from "@/components/workspace/WiBadge";
import { FILES_COPY } from "@/files/copy";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { FileTypePill } from "./FileTypePill";
import { FileMetaLine } from "./parts";
import { ReattachAdvice } from "./ReattachAdvice";

// Web `STATUS_ICON` (lucide Clock / FileX2 / AlertCircle; Loader2 spins) on the
// app's glyphs — `info` / `document` stand in until Integration adds `clock`
// ({ ios: "clock", android: "schedule" }) and `fileX` ({ ios: "doc", android:
// "scan_delete" }) to Icon.tsx. «processing» is a spinner.
const STATUS_ICON: Record<"pending" | "empty" | "failed", IconName> = {
  pending: "info",
  empty: "document",
  failed: "error",
};

export interface FileCardProps {
  file: FileCardModel;
  onOpen: (itemId: string) => void;
  /** The «WI-3» alias — pane only (it is per conversation). */
  showWiBadge?: boolean;
}

/**
 * One file in the pane's «الملفات» tab — web `FileCard` (plan §3.2): type
 * pill · title · the first two lines of the summary · pages · date, with the
 * WI badge. States from `metadata.ocr_status`: not read yet (read when the
 * message is sent), «جارٍ استخراج النص…» only while that read runs, nothing
 * to read / a failed read, and «لا يوجد ملخص بعد» for a read file without one.
 */
export const FileCard = memo(function FileCard({ file, onOpen, showWiBadge = false }: FileCardProps) {
  const { colours, radius } = useTheme();
  const pages = formatPageCount(file.page_count);
  const date = formatFileDate(file.created_at);

  return (
    <Pressable
      testID={`wi-file-card-${file.item_id}`}
      accessibilityRole="button"
      accessibilityLabel={file.title}
      onPress={() => onOpen(file.item_id)}
      style={({ pressed }) => [
        styles.card,
        {
          borderColor: withAlpha(colours.border, 0.5),
          backgroundColor: pressed ? withAlpha(colours.surface2, 0.4) : colours.surface1,
          borderRadius: radius.default,
        },
      ]}
    >
      <View style={styles.head}>
        <FileTypePill docType={file.doc_type} />
        <AppText variant="sm" weight={500} numberOfLines={1} style={styles.title}>
          {file.title}
        </AppText>
      </View>

      <CardSummary file={file} />
      {file.reattach_advised ? <ReattachAdvice style={styles.advice} /> : null}

      <View style={styles.meta}>
        {showWiBadge ? <WiBadge seq={file.wi_seq} /> : null}
        <FileMetaLine pages={pages} date={date} style={styles.shrink} />
      </View>
    </Pressable>
  );
});

function CardSummary({ file }: { file: FileCardModel }) {
  const { colours } = useTheme();
  if (file.status !== "ready") {
    const failed = file.status === "failed";
    const fg = failed ? colours.destructive : colours.textMuted;
    return (
      <View style={styles.status}>
        {file.status === "processing" ? (
          <ActivityIndicator size="small" color={fg} style={styles.spinner} />
        ) : (
          <Icon name={STATUS_ICON[file.status]} size={14} colour={fg} />
        )}
        <AppText variant="sm" style={[styles.shrink, { color: fg }]}>
          {FILE_STATUS_COPY[file.status]}
        </AppText>
      </View>
    );
  }
  if (!file.summary_preview.trim()) {
    return (
      <AppText variant="sm" style={[styles.summary, { color: withAlpha(colours.textMuted, 0.7) }]}>
        {FILES_COPY.noSummary}
      </AppText>
    );
  }
  return (
    <AppText variant="sm" tone="muted" numberOfLines={2} style={styles.summary}>
      {file.summary_preview}
    </AppText>
  );
}

const styles = StyleSheet.create({
  card: { padding: 12, borderWidth: StyleSheet.hairlineWidth },
  head: { flexDirection: "row", alignItems: "center", gap: 8, minWidth: 0 },
  title: { flex: 1 },
  status: { flexDirection: "row", alignItems: "center", gap: 6, marginTop: 6 },
  spinner: { transform: [{ scale: 0.7 }], width: 14, height: 14 },
  summary: { marginTop: 6 },
  advice: { marginTop: 8 },
  meta: { flexDirection: "row", alignItems: "center", gap: 6, marginTop: 8, minWidth: 0 },
  shrink: { flexShrink: 1 },
});
