import { memo } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import { fileTypePillLabel, formatFileDate, formatPageCount, type LibraryFile } from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { FILES_COPY } from "@/files/copy";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { FileCardMenu } from "./FileCardMenu";
import { fileFamilyStyle, tintColour } from "./file-type-style";
import { fileFormatLabel } from "./files-model";
import { FileTypeTile } from "./FileTypeTile";
import { DashedRule, FileMetaLine } from "./parts";
import { ReattachAdvice } from "./ReattachAdvice";

export interface FileDocCardProps {
  file: LibraryFile;
  /** The whole card opens the file page. */
  onOpen: (file: LibraryFile) => void;
  onRequestDelete: (file: LibraryFile) => void;
}

/**
 * One file on /files — web `FileDocCard`, a "document tile": the type's icon
 * on its family tint leads, a slim spine on the START edge (the binding side
 * of an Arabic document) in the family's tint, the bold title (2 lines), the
 * summary (3 lines, else «لا يوجد ملخص بعد»), a dashed rule like the fold of
 * a page, then pages · date and «مقسّم إلى أقسام» when the file opens as an
 * outline. The «⋮» keeps the top END corner to itself.
 */
export const FileDocCard = memo(function FileDocCard({ file, onOpen, onRequestDelete }: FileDocCardProps) {
  const { colours, radius, shadows } = useTheme();
  const family = fileFamilyStyle(file.doc_type);
  const typeLabel = fileTypePillLabel(file.doc_type);
  const label = typeLabel ?? fileFormatLabel(file.mime_type);
  const pages = formatPageCount(file.page_count);
  const date = formatFileDate(file.created_at);
  const summary = (file.summary_preview ?? "").trim();

  return (
    // The shadow sits on the wrapper: the card itself clips (rounded spine).
    <View style={[styles.root, { borderRadius: radius.xl, boxShadow: shadows.shadowSm }]}>
      <Pressable
        testID={`file-card-${file.item_id}`}
        accessibilityRole="button"
        accessibilityLabel={label ? `${label}، ${file.title}` : file.title}
        onPress={() => onOpen(file)}
        style={({ pressed }) => [
          styles.card,
          {
            borderColor: pressed ? withAlpha(colours.primary, 0.3) : colours.border,
            backgroundColor: colours.surface1,
            borderRadius: radius.xl,
          },
        ]}
      >
        <View style={[styles.spine, { backgroundColor: tintColour(colours, family.spine) }]} />

        <View style={styles.head}>
          <FileTypeTile docType={file.doc_type} />
          {label ? (
            <AppText
              variant="xs"
              weight={typeLabel ? 600 : 500}
              numberOfLines={1}
              style={[styles.shrink, { color: typeLabel ? tintColour(colours, family.label) : colours.textMuted }]}
            >
              {label}
            </AppText>
          ) : null}
        </View>

        <AppText variant="sm" weight={700} numberOfLines={2} style={styles.title}>
          {file.title}
        </AppText>

        {summary ? (
          <AppText variant="xs" tone="muted" numberOfLines={3} style={styles.summary}>
            {summary}
          </AppText>
        ) : (
          <AppText variant="xs" style={[styles.summary, { color: withAlpha(colours.textMuted, 0.7) }]}>
            {FILES_COPY.noSummary}
          </AppText>
        )}

        {file.reattach_advised ? <ReattachAdvice style={styles.advice} /> : null}

        <View style={styles.footer}>
          <DashedRule colour={colours.border} />
          <View style={styles.footerRow}>
            <FileMetaLine pages={pages} date={date} style={styles.shrink} />
            {file.has_sections ? (
              <View style={styles.sections}>
                <Icon name="sections" size={14} colour={colours.textMuted} />
                <AppText variant="xs" tone="muted" numberOfLines={1}>
                  {FILES_COPY.hasSections}
                </AppText>
              </View>
            ) : null}
          </View>
        </View>
      </Pressable>

      <FileCardMenu
        onOpen={() => onOpen(file)}
        onRequestDelete={() => onRequestDelete(file)}
        style={styles.menu}
        testID={`file-card-menu-${file.item_id}`}
      />
    </View>
  );
});

const styles = StyleSheet.create({
  root: { position: "relative" },
  card: { overflow: "hidden", borderWidth: StyleSheet.hairlineWidth, padding: 16, paddingStart: 20 },
  spine: { position: "absolute", top: 0, bottom: 0, start: 0, width: 4 },
  head: { flexDirection: "row", alignItems: "center", gap: 10, paddingEnd: 32, minWidth: 0 },
  shrink: { flexShrink: 1 },
  title: { marginTop: 12 },
  summary: { marginTop: 6 },
  advice: { marginTop: 10 },
  footer: { paddingTop: 16 },
  footerRow: { flexDirection: "row", alignItems: "center", flexWrap: "wrap", gap: 6, paddingTop: 10 },
  sections: { flexDirection: "row", alignItems: "center", gap: 4, marginStart: "auto" },
  menu: { position: "absolute", top: 8, end: 8 },
});
