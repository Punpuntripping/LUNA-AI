import { memo } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import { FILE_REFS_AR, type FileRefRow } from "@contracts";

import { AppText } from "@/components/AppText";
import { useTheme } from "@/theme/ThemeProvider";
import { typeVariants } from "@/theme/typography";

import { FileRefSquare } from "./FileRefChip";
import { FILE_REF_SQUARE_CHROME, fileRefListLine } from "./file-refs-model";

export interface FileRefListProps {
  /** The report's rows in «من مستنداتك» order (`useReportFileRefs().listed`). */
  rows: FileRefRow[];
  /** A line → the same sheet as the chip (`useReportFileRefs().open`). */
  onOpen: (ref: string) => void;
}

/**
 * «من مستنداتك (n)» (port of the web's FileRefList.tsx, plan D9): under
 * «المراجع», one line per cited part of the user's own files, in order of first
 * mention — the section's square, «أسباب الحكم — الحكم المرفق» and its pages;
 * a whole document shows the file icon and its title. A file deleted on purpose
 * reads muted. Renders nothing when the report cites no file.
 */
export const FileRefList = memo(function FileRefList({ rows, onOpen }: FileRefListProps) {
  const { colours } = useTheme();
  if (rows.length === 0) return null;
  return (
    <View style={[styles.root, { borderTopColor: colours.border }]} testID="file-refs-list">
      <AppText variant="sm" weight={600} accessibilityRole="header" style={styles.title}>
        {`${FILE_REFS_AR.listTitle} `}
        <AppText variant="sm" weight={600} tone="muted">{`(${rows.length})`}</AppText>
      </AppText>
      <View style={styles.list}>
        {rows.map((row) => (
          <FileRefLine key={row.ref_id} row={row} onOpen={onOpen} />
        ))}
      </View>
    </View>
  );
});

function FileRefLine({ row, onOpen }: { row: FileRefRow; onOpen: (ref: string) => void }) {
  const { colours, radius } = useTheme();
  const { text, pages } = fileRefListLine(row);
  const tone = row.available ? "primary" : "muted";
  return (
    <Pressable
      testID={`file-ref-line-${row.ref_id}`}
      accessibilityRole="button"
      accessibilityLabel={pages ? `${text} (${pages})` : text}
      onPress={() => onOpen(row.ref_id)}
      style={({ pressed }) => [
        styles.line,
        { borderRadius: radius.md },
        pressed && { backgroundColor: colours.surface2 },
      ]}
    >
      <FileRefSquare row={row} style={styles.lead} />
      {/* flex: 1 — never shrink-wrapped (a self-measured Naskh label loses
          its last glyph at large font scales on Android, QA F3). */}
      <AppText variant="sm" tone={tone} style={styles.label}>
        {text}
        {pages ? (
          <AppText variant="xs" tone="muted">
            {`  (${pages})`}
          </AppText>
        ) : null}
      </AppText>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  // Web: mt-6 border-t pt-4.
  root: { marginTop: 24, paddingTop: 16, borderTopWidth: StyleSheet.hairlineWidth },
  title: { marginBottom: 12 },
  list: { gap: 4 },
  // Web: flex items-start gap-2 px-1.5 py-1 text-sm leading-6.
  line: { flexDirection: "row", alignItems: "flex-start", gap: 8, paddingHorizontal: 6, paddingVertical: 4 },
  // Centres the square (xs line + 4) on the label's first line (sm line).
  lead: { marginTop: Math.max(0, Math.round((typeVariants.sm.lineHeight - typeVariants.xs.lineHeight - FILE_REF_SQUARE_CHROME) / 2)) },
  label: { flex: 1 },
});
