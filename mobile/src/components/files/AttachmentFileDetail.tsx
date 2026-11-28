import { ActivityIndicator, StyleSheet, View } from "react-native";

import type { WorkspaceItem } from "@contracts";

import type { ManageActions } from "@/components/artifact/WorkspaceItemActionBar";
import { AttachmentViewer, PartialReadNote } from "@/components/workspace/AttachmentViewer";
import { hasPartialReadNote, partialReadMeta } from "@/components/workspace/workspace-model";
import { useLibraryFile } from "@/files/use-files";
import { useTheme } from "@/theme/ThemeProvider";

import { FileViewer } from "./FileViewer";

/**
 * An attachment opened from «المخرجات» with «الملفات» on (web WorkspacePane
 * `AttachmentFileDetail`). A file whose text has been extracted is shown by
 * `FileViewer` from `GET /files/{id}` (summary, sections). A file with no text
 * yet (not sent, OCR empty or failed) has nothing for that view to show and
 * keeps `AttachmentViewer` — its original-file fallback and OCR status line —
 * as does any file the endpoint fails on, so the screen never loses an item it
 * could show before.
 */
export function AttachmentFileDetail({
  item,
  bottomInset,
  manage,
}: {
  item: WorkspaceItem;
  bottomInset: number;
  manage?: ManageActions;
}) {
  const { colours } = useTheme();
  const hasText = (item.content_md ?? "").trim().length > 0;
  const { data, isPending, isError } = useLibraryFile(hasText ? item.item_id : undefined);
  const meta = partialReadMeta(item.metadata);

  if (!hasText || isError) return <AttachmentViewer item={item} bottomInset={bottomInset} manage={manage} />;
  if (isPending || !data) {
    return (
      <View style={styles.centre}>
        <ActivityIndicator color={colours.textMuted} />
      </View>
    );
  }
  return (
    <FileViewer
      file={data}
      variant="pane"
      bottomInset={bottomInset}
      notice={hasPartialReadNote(meta) ? <PartialReadNote meta={meta} /> : undefined}
    />
  );
}

const styles = StyleSheet.create({
  centre: { flex: 1, alignItems: "center", justifyContent: "center", padding: 32 },
});
