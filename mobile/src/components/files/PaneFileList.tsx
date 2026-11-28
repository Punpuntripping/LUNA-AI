import { FlashList } from "@shopify/flash-list";
import { useCallback, useMemo, type ReactElement } from "react";
import { StyleSheet, View, type RefreshControlProps } from "react-native";

import { sortFilesNewestFirst, workspaceAttachmentCardModel, type WorkspaceItem } from "@contracts";

import { useIsExtracting } from "@/chat/stream-store";
import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { WorkspaceCard } from "@/components/workspace/WorkspaceCard";
import { FILES_COPY } from "@/files/copy";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { FileCard } from "./FileCard";
import { SkeletonBox } from "./parts";

type Row = { type: "pinned"; key: string; item: WorkspaceItem } | { type: "file"; key: string; item: WorkspaceItem };

export interface PaneFileListProps {
  conversationId: string;
  /** The conversation's `attachment` items (already filtered by kind). */
  items: WorkspaceItem[] | undefined;
  /** The «النصوص المثبّتة» card when it is listed here instead of under
   *  «العناصر» (`FILE_PINNED_TEXTS_UI_*`) — above the files, the same card. */
  pinnedItems: WorkspaceItem[];
  isLoading: boolean;
  onOpen: (itemId: string) => void;
  refreshControl?: ReactElement<RefreshControlProps>;
}

/**
 * The pane's «الملفات» tab (web PaneFileList, plan §3.1): the conversation's
 * files as file cards, newest first, each with its WI badge — and the
 * pinned-texts card above them when it lives here. A file without
 * `ocr_status` reads «جارٍ استخراج النص…» only while this conversation's send
 * is really extracting (`useIsExtracting`).
 */
export function PaneFileList({ conversationId, items, pinnedItems, isLoading, onOpen, refreshControl }: PaneFileListProps) {
  const { colours, radius } = useTheme();
  const extracting = useIsExtracting(conversationId);
  const rows = useMemo<Row[]>(
    () => [
      ...pinnedItems.map((item) => ({ type: "pinned" as const, key: item.item_id, item })),
      ...sortFilesNewestFirst(items ?? []).map((item) => ({ type: "file" as const, key: item.item_id, item })),
    ],
    [items, pinnedItems],
  );
  const openPinned = useCallback((item: WorkspaceItem) => onOpen(item.item_id), [onOpen]);

  if (isLoading) {
    return (
      <View style={styles.skeletons} accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
        {Array.from({ length: 4 }).map((_, i) => (
          <SkeletonBox key={i} height={80} radius={radius.default} alpha={1} />
        ))}
      </View>
    );
  }

  const renderItem = ({ item: row }: { item: Row }) => (
    <View style={styles.cardWrap}>
      {row.type === "pinned" ? (
        <WorkspaceCard item={row.item} onPress={openPinned} />
      ) : (
        <FileCard file={workspaceAttachmentCardModel(row.item, { extracting })} onOpen={onOpen} showWiBadge />
      )}
    </View>
  );

  return (
    <FlashList
      data={rows}
      extraData={extracting}
      keyExtractor={(row) => row.key}
      getItemType={(row) => row.type}
      renderItem={renderItem}
      contentContainerStyle={styles.listContent}
      refreshControl={refreshControl}
      ListEmptyComponent={
        <View style={styles.empty} testID="wi-files-empty">
          <Icon name="attachFile" size={40} colour={withAlpha(colours.textMuted, 0.5)} />
          <AppText variant="sm" tone="muted" align="center">
            {FILES_COPY.paneFilesEmpty}
          </AppText>
        </View>
      }
      testID="wi-files-list"
    />
  );
}

const styles = StyleSheet.create({
  skeletons: { gap: 8, padding: 12 },
  listContent: { padding: 8, paddingBottom: 16 },
  cardWrap: { paddingBottom: 6 },
  empty: { alignItems: "center", justifyContent: "center", gap: 12, padding: 32 },
});
