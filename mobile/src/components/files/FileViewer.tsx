import { FlashList } from "@shopify/flash-list";
import { useCallback, useMemo, useState, type ReactNode } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import {
  filterSectionsByOwner,
  fileTypePillLabel,
  formatFileDate,
  formatPageCount,
  groupSectionsByDocument,
  sectionOwnerGroups,
  type LibraryFileDetail,
} from "@contracts";

import { ActionSheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { copyActions } from "@/components/CopyMenu";
import { Icon, type IconName } from "@/components/Icon";
import { Markdown } from "@/components/markdown/Markdown";
import { OriginalFileView } from "@/components/workspace/AttachmentViewer";
import { FILES_COPY } from "@/files/copy";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { fileFamilyStyle, tintColour } from "./file-type-style";
import {
  activeOwnerKey,
  allSectionsExpanded,
  sectionListRows,
  textBlocks,
  toggleAllSections,
  toggleSection,
  type SectionListRow,
} from "./files-model";
import { OwnerFilter, SectionListItem, SectionsHeading } from "./FileSections";
import { FileTypePill } from "./FileTypePill";
import { FileTypeTile } from "./FileTypeTile";
import { FileMetaLine } from "./parts";
import { PinnedTexts } from "./PinnedTexts";
import { ReattachAdvice } from "./ReattachAdvice";

export interface FileViewerProps {
  file: LibraryFileDetail;
  /**
   * `page` — `/files/{id}`: the type tile + title as the page heading.
   * `pane` — an attachment opened from «المخرجات», whose header already shows
   * the title and the WI badge, so the viewer starts at the meta line.
   */
  variant?: "page" | "pane";
  /** Shown above everything — the pane passes the partial-read note. */
  notice?: ReactNode;
  /** Safe-area bottom inset of the host. */
  bottomInset: number;
}

type ViewerRow = SectionListRow | { type: "text"; key: string; text: string };

/**
 * One opened file (web FileViewer, plan §3.3), for the pane and for
 * `/files/{id}` alike:
 * - header: page — type tile, type label, title, pages · date; pane — type
 *   pill, pages · date;
 * - toolbar: «الملف الأصلي» while the original can still be opened (else the
 *   retention line), «نسخ النص» (the full extracted text);
 * - the full stored summary, collapsible (open);
 * - the sections when the file has a fresh map; otherwise (`sections: null`)
 *   the whole extracted text, then the file's «الإحالات» once each.
 * One virtualised list: a long text or a 318-section outline renders only what
 * is on screen.
 */
export function FileViewer({ file, variant = "page", notice, bottomInset }: FileViewerProps) {
  const { colours } = useTheme();
  const [showOriginal, setShowOriginal] = useState(false);
  const [copyOpen, setCopyOpen] = useState(false);
  const text = file.content_md ?? "";
  const pages = formatPageCount(file.page_count);
  const date = formatFileDate(file.created_at);

  // --- sections (web FileSections) ---
  const sections = file.sections;
  const documents = file.documents;
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(() => new Set());
  const [ownerKey, setOwnerKey] = useState<string | null>(null);
  const ownerGroups = useMemo(() => (sections ? sectionOwnerGroups(sections) : []), [sections]);
  const activeOwner = activeOwnerKey(ownerKey, ownerGroups);
  const visible = useMemo(() => (sections ? filterSectionsByOwner(sections, activeOwner) : []), [sections, activeOwner]);
  const allExpanded = allSectionsExpanded(visible, expanded);
  const toggle = useCallback((seq: number) => setExpanded((prev) => toggleSection(prev, seq)), []);

  const rows = useMemo<ViewerRow[]>(() => {
    if (sections) return sectionListRows(groupSectionsByDocument(visible, documents ?? []), expanded);
    return textBlocks(text).map((block, i) => ({ type: "text", key: `t-${i}`, text: block }));
  }, [sections, visible, documents, expanded, text]);

  if (showOriginal && file.original_available) {
    // Same shape as the attachment viewer's original mode: a bar with the way
    // back, then the signed-URL view filling the rest.
    return (
      <View style={styles.root}>
        <View style={[styles.originalBar, { borderBottomColor: colours.border, backgroundColor: withAlpha(colours.surface2, 0.3) }]}>
          <ToolbarButton icon="scanText" label={FILES_COPY.extractedText} onPress={() => setShowOriginal(false)} testID="file-extracted" />
        </View>
        <OriginalFileView
          itemId={file.item_id}
          mimeType={file.mime_type}
          filename={file.filename ?? file.title}
          bottomPad={bottomInset + 12}
        />
      </View>
    );
  }

  const line = withAlpha(colours.border, 0.6);
  const header = (
    <View>
      {notice}
      <View style={[styles.pad, variant === "pane" ? styles.padPane : styles.padPage]}>
        {variant === "page" ? (
          <PageHeader file={file} pages={pages} date={date} />
        ) : (
          <View style={styles.paneMeta}>
            <FileTypePill docType={file.doc_type} />
            <FileMetaLine pages={pages} date={date} />
          </View>
        )}

        {file.reattach_advised ? <ReattachAdvice style={styles.advice} /> : null}

        <View style={[styles.toolbar, { borderColor: line }]}>
          {file.original_available ? (
            <ToolbarButton icon="document" label={FILES_COPY.original} onPress={() => setShowOriginal(true)} testID="file-original" />
          ) : (file.original_purged ?? true) ? (
            // Said only when the retention sweep removed the original; an
            // original unavailable for another reason shows nothing here (an
            // older backend does not send the field: keep its old meaning).
            <AppText variant="xs" tone="muted" style={styles.purged}>
              {FILES_COPY.purged}
            </AppText>
          ) : null}
          <ToolbarButton icon="copy" label={FILES_COPY.copyText} onPress={() => setCopyOpen(true)} testID="file-copy" />
        </View>

        {file.summary?.trim() ? <SummaryBlock summary={file.summary} /> : null}

        {sections ? (
          <>
            <SectionsHeading
              count={visible.length}
              allExpanded={allExpanded}
              onToggleAll={() => setExpanded((prev) => toggleAllSections(visible, prev))}
            />
            <OwnerFilter groups={ownerGroups} total={sections.length} active={activeOwner} onChange={setOwnerKey} />
          </>
        ) : (
          <View style={styles.fullTextHead}>
            <AppText variant="sm" weight={600} accessibilityRole="header">
              {FILES_COPY.extractedText}
            </AppText>
            {rows.length === 0 ? (
              <AppText variant="sm" tone="muted">
                {FILES_COPY.noText}
              </AppText>
            ) : null}
          </View>
        )}
      </View>
    </View>
  );

  const footer = (
    <View style={[styles.footer, { paddingBottom: 32 + bottomInset }]}>
      {/* No sections to hang them under: the file's pinned texts, once each. */}
      {!sections ? <PinnedTexts pins={file.pinned_texts} style={styles.filePins} /> : null}
    </View>
  );

  const renderItem = ({ item: row }: { item: ViewerRow }) =>
    row.type === "text" ? (
      <View style={[styles.pad, styles.textBlock]}>
        <Markdown content={row.text} variant="reader" />
      </View>
    ) : (
      <SectionListItem row={row} onToggle={toggle} />
    );

  return (
    <View style={styles.root}>
      <FlashList
        data={rows}
        keyExtractor={(row) => row.key}
        getItemType={(row) => row.type}
        renderItem={renderItem}
        ListHeaderComponent={header}
        ListFooterComponent={footer}
        testID="file-viewer"
      />
      <ActionSheet
        visible={copyOpen}
        onClose={() => setCopyOpen(false)}
        actions={copyActions(() => text)}
        testID="file-copy-sheet"
      />
    </View>
  );
}

/** The file page's header (web `PageHeader`): type tile + label, title, pages · date. */
function PageHeader({ file, pages, date }: { file: LibraryFileDetail; pages: string; date: string }) {
  const { colours } = useTheme();
  const label = fileTypePillLabel(file.doc_type);
  return (
    <View style={styles.pageHeader}>
      <FileTypeTile docType={file.doc_type} size="lg" style={styles.pageTile} />
      <View style={styles.flex}>
        {label ? (
          <AppText variant="xs" weight={600} style={{ color: tintColour(colours, fileFamilyStyle(file.doc_type).label) }}>
            {label}
          </AppText>
        ) : null}
        <AppText variant="xl" weight={600} accessibilityRole="header" selectable>
          {file.title}
        </AppText>
        <FileMetaLine pages={pages} date={date} style={styles.pageMeta} />
      </View>
    </View>
  );
}

/** «الملخص» — the full stored summary, open by default (web `SummaryBlock`).
 *  Model output over an untrusted document: markdown images are dropped
 *  (the shared Markdown preprocessing). */
function SummaryBlock({ summary }: { summary: string }) {
  const { colours, radius } = useTheme();
  const [open, setOpen] = useState(true);
  const line = withAlpha(colours.border, 0.6);
  return (
    <View style={[styles.summary, { borderColor: line, borderRadius: radius.default, backgroundColor: withAlpha(colours.surface2, 0.3) }]}>
      <Pressable
        testID="file-summary-toggle"
        accessibilityRole="button"
        accessibilityState={{ expanded: open }}
        onPress={() => setOpen((o) => !o)}
        style={({ pressed }) => [styles.summaryHead, pressed && { backgroundColor: withAlpha(colours.surface2, 0.3) }]}
      >
        <Icon name={open ? "chevronDown" : "chevronForward"} size={14} colour={colours.textMuted} />
        <AppText variant="sm" weight={600}>
          {FILES_COPY.summary}
        </AppText>
      </Pressable>
      {open ? (
        <View style={[styles.summaryBody, { borderTopColor: line }]}>
          <Markdown content={summary} variant="reader" />
        </View>
      ) : null}
    </View>
  );
}

/** A quiet labelled button of the viewer toolbar (web ghost `Button size="sm"`). */
function ToolbarButton({ icon, label, onPress, testID }: { icon: IconName; label: string; onPress: () => void; testID?: string }) {
  const { colours } = useTheme();
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={label}
      hitSlop={4}
      onPress={onPress}
      style={({ pressed }) => [styles.toolButton, { opacity: pressed ? 0.6 : 1 }]}
    >
      <Icon name={icon} size={14} colour={colours.textMuted} />
      <AppText variant="xs" tone="muted">
        {label}
      </AppText>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  flex: { flex: 1, minWidth: 0 },
  pad: { paddingHorizontal: 16 },
  padPane: { paddingTop: 12 },
  padPage: { paddingTop: 8 },
  paneMeta: { flexDirection: "row", alignItems: "center", flexWrap: "wrap", columnGap: 8, rowGap: 4 },
  advice: { marginTop: 12 },
  toolbar: {
    flexDirection: "row",
    alignItems: "center",
    flexWrap: "wrap",
    gap: 4,
    marginTop: 12,
    paddingVertical: 4,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  toolButton: { flexDirection: "row", alignItems: "center", gap: 6, minHeight: 36, paddingHorizontal: 8 },
  purged: { paddingHorizontal: 8, flexShrink: 1 },
  originalBar: { flexDirection: "row", alignItems: "center", paddingHorizontal: 12, paddingVertical: 4, borderBottomWidth: StyleSheet.hairlineWidth },
  pageHeader: { flexDirection: "row", alignItems: "flex-start", gap: 14 },
  pageTile: { marginTop: 4 },
  pageMeta: { marginTop: 6 },
  summary: { marginTop: 16, borderWidth: StyleSheet.hairlineWidth, overflow: "hidden" },
  summaryHead: { flexDirection: "row", alignItems: "center", gap: 8, minHeight: 44, paddingHorizontal: 16 },
  summaryBody: { borderTopWidth: StyleSheet.hairlineWidth, paddingHorizontal: 16, paddingVertical: 12 },
  fullTextHead: { marginTop: 24, marginBottom: 8, gap: 8 },
  textBlock: { paddingBottom: 12 },
  footer: { paddingHorizontal: 16 },
  filePins: { marginTop: 16 },
});
