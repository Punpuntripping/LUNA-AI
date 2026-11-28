import { Image } from "expo-image";
import { useState } from "react";
import { ActivityIndicator, StyleSheet, View } from "react-native";

import { isWiPreviewLocked, wiPreviewVisibleContent, type WorkspaceItem } from "@contracts";

import { errorMessage } from "@/api/errors";
import { AppText } from "@/components/AppText";
import { ActionChip } from "@/components/artifact/ActionChip";
import { ACTION_BAR_SPACE, WorkspaceItemActionBar, type ManageActions } from "@/components/artifact/WorkspaceItemActionBar";
import { ReattachAdvice } from "@/components/files/ReattachAdvice";
import { openInBrowser } from "@/components/source/exits";
import { useTheme } from "@/theme/ThemeProvider";

import { MarkdownScroll } from "./MarkdownScroll";
import { useWorkspaceFileUrl } from "./use-workspace";
import { WiPreviewWall } from "./WiPreviewWall";
import {
  attachmentMeta,
  attachmentView,
  ATTACHMENT_TEXTS,
  hasPartialReadNote,
  originalFileMode,
  partialReadLines,
  partialReadMeta,
  type PartialReadMeta,
} from "./workspace-model";

export interface AttachmentViewerProps {
  item: WorkspaceItem;
  bottomInset: number;
  manage?: ManageActions;
}

/**
 * An `attachment` — web AttachmentRenderer: the OCR extraction first (exactly
 * what the agents read), «الملف الأصلي» switches to the original (signed URL
 * from `GET /workspace/{id}/file`) and «النص المستخرج» back. No text yet → the
 * original with the OCR status line. Purged original → the text alone, or
 * only the reason when nothing was extracted. «ننصح بإعادة إرفاق هذا الملف»
 * (`reattach_advised`) and the partial-read note sit above the text, as on the
 * web. (Attachments are never preview-locked; a `preview` would still show only
 * its visible part + wall.)
 */
export function AttachmentViewer({ item, bottomInset, manage }: AttachmentViewerProps) {
  const { colours } = useTheme();
  const [showOriginal, setShowOriginal] = useState(false);
  const view = attachmentView(item, showOriginal);
  const ocrText = wiPreviewVisibleContent(item).trim();
  const previewLocked = isWiPreviewLocked(item);
  const partial = partialReadMeta(item.metadata);
  const reattach = item.reattach_advised === true ? <ReattachAdvice variant="banner" /> : null;

  let body;
  if (view.kind === "ocr") {
    body = (
      <>
        {reattach}
        {hasPartialReadNote(partial) ? <PartialReadNote meta={partial} /> : null}
        <View style={[styles.toolbar, { borderBottomColor: colours.border }]}>
          {view.purged ? (
            <AppText variant="xs" tone="muted">
              {ATTACHMENT_TEXTS.purged}
            </AppText>
          ) : (
            <ActionChip label={ATTACHMENT_TEXTS.original} variant="ghost" onPress={() => setShowOriginal(true)} testID="wi-attachment-original" />
          )}
        </View>
        <MarkdownScroll
          content={ocrText}
          bottomInset={bottomInset}
          fadeEnd={previewLocked}
          footer={previewLocked ? <WiPreviewWall /> : undefined}
          testID="wi-attachment-ocr"
        />
      </>
    );
  } else if (view.kind === "purged-empty") {
    body = (
      <View style={[styles.centre, { paddingBottom: ACTION_BAR_SPACE + bottomInset }]}>
        <AppText variant="sm" tone="muted" align="center">
          {ATTACHMENT_TEXTS.purged}
        </AppText>
        <AppText variant="xs" tone="muted" align="center">
          {view.detail}
        </AppText>
      </View>
    );
  } else {
    const meta = attachmentMeta(item);
    body = (
      <>
        {reattach}
        {view.canBack ? (
          <View style={[styles.toolbar, { borderBottomColor: colours.border, backgroundColor: colours.surface2 }]}>
            <ActionChip label={ATTACHMENT_TEXTS.extracted} variant="ghost" onPress={() => setShowOriginal(false)} testID="wi-attachment-extracted" />
          </View>
        ) : view.banner ? (
          <View style={[styles.banner, { borderBottomColor: colours.border, backgroundColor: colours.surface2 }]} accessibilityRole="text">
            <AppText variant="xs" tone="muted">
              {view.banner}
            </AppText>
          </View>
        ) : null}
        <OriginalFileView
          itemId={item.item_id}
          mimeType={meta.mimeType}
          filename={meta.filename ?? item.title}
          bottomPad={ACTION_BAR_SPACE + bottomInset + 12}
        />
      </>
    );
  }

  return (
    <View style={styles.root}>
      {body}
      <WorkspaceItemActionBar
        copyText={view.kind === "ocr" ? ocrText : ""}
        copyLabel={ATTACHMENT_TEXTS.copyExtracted}
        bottomInset={bottomInset}
        manage={manage}
      />
    </View>
  );
}

/**
 * The lasting record of a partial read (web `PartialReadNote`, plan
 * ocr_page_budget.md D8): which pages the reading allowance covered. Also the
 * «الملفات» file viewer's notice in the pane (same banner, same place).
 */
export function PartialReadNote({ meta }: { meta: PartialReadMeta }) {
  const { colours } = useTheme();
  const lines = partialReadLines(meta);
  if (lines.length === 0) return null;
  return (
    <View
      style={[styles.partial, { backgroundColor: colours.warningBg, borderBottomColor: colours.border }]}
      accessibilityRole="text"
      testID="wi-partial-read"
    >
      {lines.map((line, i) => (
        <AppText key={i} variant="xs" style={{ color: colours.warningFg }}>
          {line}
        </AppText>
      ))}
    </View>
  );
}

/**
 * The raw file from its signed URL (web `OriginalFileView`): an image inline
 * (web `<img>`); a PDF / anything else opens in the in-app browser (web
 * `<iframe>` / download link). Plain props, so the «الملفات» viewer — which has
 * the item id, MIME type and file name from `GET /files/{id}` but no
 * `WorkspaceItem` — uses it too. `bottomPad` clears whatever is docked below.
 */
export function OriginalFileView({
  itemId,
  mimeType,
  filename,
  bottomPad,
}: {
  itemId: string;
  mimeType: string | null | undefined;
  filename: string;
  bottomPad: number;
}) {
  const { colours, radius } = useTheme();
  const file = useWorkspaceFileUrl(itemId, true);
  const pad = { paddingBottom: bottomPad };

  if (file.isPending) {
    return (
      <View style={[styles.centre, pad]}>
        <ActivityIndicator color={colours.primary} />
        <AppText variant="sm" tone="muted">
          {ATTACHMENT_TEXTS.loading}
        </AppText>
      </View>
    );
  }
  if (file.isError || !file.data?.url) {
    return (
      <View style={[styles.centre, pad]}>
        <AppText variant="sm" tone="destructive" align="center">
          {ATTACHMENT_TEXTS.loadFailed}
        </AppText>
        {file.isError ? (
          <AppText variant="xs" tone="muted" align="center">
            {errorMessage(file.error, "")}
          </AppText>
        ) : null}
        <ActionChip label="إعادة المحاولة" variant="ghost" onPress={() => void file.refetch()} />
      </View>
    );
  }

  const url = file.data.url;
  if (originalFileMode(mimeType ?? undefined) === "image") {
    return (
      <View style={[styles.imageWrap, pad, { backgroundColor: colours.surface2 }]}>
        <Image
          source={{ uri: url }}
          style={[styles.image, { borderRadius: radius.md }]}
          contentFit="contain"
          accessibilityLabel={filename}
          testID="wi-attachment-image"
        />
      </View>
    );
  }

  return (
    <View style={[styles.centre, pad]}>
      <AppText variant="base" weight={600} align="center" numberOfLines={3}>
        {filename}
      </AppText>
      <ActionChip label={ATTACHMENT_TEXTS.openFile} variant="filled" onPress={() => openInBrowser(url)} testID="wi-attachment-open" />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  toolbar: { flexDirection: "row", alignItems: "center", paddingHorizontal: 12, paddingVertical: 4, minHeight: 44, borderBottomWidth: StyleSheet.hairlineWidth },
  banner: { paddingHorizontal: 16, paddingVertical: 8, borderBottomWidth: StyleSheet.hairlineWidth },
  partial: { paddingHorizontal: 12, paddingVertical: 6, borderBottomWidth: StyleSheet.hairlineWidth },
  centre: { flex: 1, alignItems: "center", justifyContent: "center", gap: 12, padding: 24 },
  imageWrap: { flex: 1, padding: 12 },
  image: { flex: 1, width: "100%" },
});
