import { FlashList } from "@shopify/flash-list";
import { router } from "expo-router";
import { useCallback, useDeferredValue, useMemo, useState, type ReactNode } from "react";
import { RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import {
  arrangeLibraryFiles,
  fileTypeChips,
  filterFilesByType,
  searchLibraryFiles,
  type FileTypeFilter,
  type LibraryFile,
} from "@contracts";

import { AppText } from "@/components/AppText";
import { ActionChip } from "@/components/artifact/ActionChip";
import { Icon } from "@/components/Icon";
import { FILES_COPY } from "@/files/copy";
import { libraryFileHref } from "@/files/hrefs";
import { useLibraryFiles } from "@/files/use-files";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { DEFAULT_FILES_VIEW, type FilesView } from "./angles/angles-model";
import { AngleMapGroups } from "./angles/AnglesViews";
import { FilesViewSwitch } from "./angles/FilesViewSwitch";
import { useAngleMapSummaries } from "./angles/use-angles";
import { DeleteFromLibrarySheet } from "./DeleteFromLibrarySheet";
import { FileDocCard } from "./FileDocCard";
import { activeTypeFilter, librarySubtitle, libraryRows, type LibraryRow } from "./files-model";
import { FilesSearchBox, FilterChip, SearchEmptyState, SkeletonBox } from "./parts";

/**
 * `/files` — «الملفات», the user's file library (web FilesPage, phone layout):
 * the header line (count, or the empty line), the switch «الخيوط» | «الملفات»
 * once the user has a map (open on «الملفات»; «الخيوط» = the maps grouped by
 * conversation, `AngleMapGroups`),
 * the search box, the type chips («الكل» + only the types this user has),
 * then one column of document tiles — grouped under type headings when more
 * than 6 files span 2 or more types (`arrangeLibraryFiles`). One `GET /files`
 * response; search and chips filter it on the client. A tile opens
 * `/files/{id}`; its «⋮» removes the file from «الملفات» only (§3.7).
 */
export function FilesScreen() {
  const { colours, radius } = useTheme();
  const insets = useSafeAreaInsets();
  const list = useLibraryFiles();

  // «الخيوط» | «الملفات» (owner, 2026-11-24): the switch shows once the user has
  // a map, open on «الملفات». Until the maps list is in, the page waits, so the
  // switch never pops in above the list.
  const { maps: angleList, hasAngles, isLoading: anglesLoading } = useAngleMapSummaries();
  const [viewChoice, setViewChoice] = useState<FilesView>(DEFAULT_FILES_VIEW);
  const view: FilesView = hasAngles ? viewChoice : "files";
  const isLoading = list.isPending || anglesLoading;

  const [query, setQuery] = useState("");
  const deferredQuery = useDeferredValue(query);
  const [typeFilter, setTypeFilter] = useState<FileTypeFilter>("all");
  const [pendingDelete, setPendingDelete] = useState<LibraryFile | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const files = useMemo(() => list.data?.files ?? [], [list.data]);
  const chips = useMemo(() => fileTypeChips(files), [files]);
  const activeFilter = activeTypeFilter(typeFilter, chips);
  const visible = useMemo(
    () => searchLibraryFiles(filterFilesByType(files, activeFilter), deferredQuery),
    [files, activeFilter, deferredQuery],
  );
  const rows = useMemo(() => libraryRows(arrangeLibraryFiles(visible)), [visible]);

  const openFile = useCallback((file: LibraryFile) => router.push(libraryFileHref(file.item_id)), []);
  const requestDelete = useCallback((file: LibraryFile) => setPendingDelete(file), []);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await list.refetch();
    } finally {
      setRefreshing(false);
    }
  }, [list]);

  const pageHeader = (
    <View style={styles.pageHeader}>
      <View style={[styles.headerTile, { backgroundColor: withAlpha(colours.primary, 0.1), borderRadius: radius.xl }]}>
        <Icon name="files" size={20} colour={colours.primary} />
      </View>
      <View style={styles.flex}>
        {isLoading ? (
          <View style={styles.subtitleSkeleton}>
            <SkeletonBox height={14} radius={radius.sm} alpha={1} />
          </View>
        ) : (
          <AppText variant="sm" tone="muted" testID="files-subtitle">
            {librarySubtitle(files.length, list.data?.total)}
          </AppText>
        )}
      </View>
    </View>
  );

  const viewSwitch: ReactNode = hasAngles ? (
    <View style={styles.switch}>
      <FilesViewSwitch value={view} onChange={setViewChoice} />
    </View>
  ) : null;

  const deleteSheet = <DeleteFromLibrarySheet file={pendingDelete} onClose={() => setPendingDelete(null)} />;

  const contentStyle = { paddingHorizontal: 16, paddingTop: 16, paddingBottom: 32 + insets.bottom };

  // «الخيوط»: a plain list of map rows (no scroller of its own) under the header.
  if (view === "angles") {
    return (
      <View style={[styles.root, { backgroundColor: colours.canvas }]}>
        <ScrollView contentContainerStyle={contentStyle} testID="files-angles">
          {pageHeader}
          {viewSwitch}
          <AngleMapGroups maps={angleList} />
        </ScrollView>
        {deleteSheet}
      </View>
    );
  }

  const listHeader = (
    <View>
      {pageHeader}
      {viewSwitch}
      {files.length > 0 ? (
        <View style={styles.search}>
          <FilesSearchBox value={query} onChange={setQuery} />
        </View>
      ) : null}
      {chips.length > 1 ? (
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          accessibilityLabel={FILES_COPY.typeChipsLabel}
          contentContainerStyle={styles.chips}
          style={styles.chipsRow}
        >
          <FilterChip
            label={FILES_COPY.allChip}
            count={files.length}
            active={activeFilter === "all"}
            onPress={() => setTypeFilter("all")}
            testID="files-chip-all"
          />
          {chips.map((chip) => (
            <FilterChip
              key={chip.type}
              label={chip.label}
              count={chip.count}
              active={activeFilter === chip.type}
              onPress={() => setTypeFilter(chip.type)}
              testID={`files-chip-${chip.type}`}
            />
          ))}
        </ScrollView>
      ) : null}
    </View>
  );

  let empty: ReactNode = null;
  if (isLoading) {
    empty = (
      <View style={styles.skeletons} accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
        {Array.from({ length: 4 }).map((_, i) => (
          <SkeletonBox key={i} height={192} radius={radius.xl} />
        ))}
      </View>
    );
  } else if (list.isError) {
    empty = (
      <View style={styles.state} testID="files-error">
        <AppText variant="sm" tone="muted" align="center">
          {FILES_COPY.loadError}
        </AppText>
        <ActionChip label={FILES_COPY.retry} onPress={() => void list.refetch()} disabled={list.isRefetching} />
      </View>
    );
  } else if (files.length === 0) {
    empty = (
      <View style={styles.state} testID="files-empty">
        <View style={[styles.emptyTile, { backgroundColor: colours.surface2, borderRadius: radius["2xl"] }]}>
          <Icon name="files" size={28} colour={colours.textMuted} />
        </View>
        <AppText variant="lg" weight={700} align="center">
          {FILES_COPY.emptyTitle}
        </AppText>
        <AppText variant="sm" tone="muted" align="center">
          {FILES_COPY.emptyHint}
        </AppText>
      </View>
    );
  } else if (visible.length === 0) {
    empty = <SearchEmptyState />;
  }

  const renderItem = ({ item: row }: { item: LibraryRow }) => {
    if (row.type === "group") {
      return (
        <View style={[styles.group, !row.first && styles.groupGap]} accessibilityRole="header">
          <AppText variant="sm" weight={600}>
            {row.label}
          </AppText>
          <AppText variant="xs" tone="muted">
            {String(row.count)}
          </AppText>
        </View>
      );
    }
    return (
      <View style={styles.cardWrap}>
        <FileDocCard file={row.file} onOpen={openFile} onRequestDelete={requestDelete} />
      </View>
    );
  };

  return (
    <View style={[styles.root, { backgroundColor: colours.canvas }]}>
      <FlashList
        data={empty ? [] : rows}
        keyExtractor={(row) => row.key}
        getItemType={(row) => row.type}
        renderItem={renderItem}
        ListHeaderComponent={listHeader}
        ListEmptyComponent={empty ? <View>{empty}</View> : null}
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        refreshControl={
          <RefreshControl refreshing={refreshing} onRefresh={() => void onRefresh()} tintColor={colours.primary} colors={[colours.primary]} />
        }
        contentContainerStyle={contentStyle}
        testID="files-list"
      />
      {deleteSheet}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
  flex: { flex: 1, minWidth: 0 },
  pageHeader: { flexDirection: "row", alignItems: "center", gap: 12, marginBottom: 20 },
  headerTile: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  subtitleSkeleton: { width: 128 },
  switch: { alignItems: "flex-start", marginBottom: 20 },
  search: { marginBottom: 16 },
  chipsRow: { marginHorizontal: -4, marginBottom: 20 },
  chips: { gap: 6, paddingHorizontal: 4, paddingBottom: 4 },
  skeletons: { gap: 16 },
  state: { alignItems: "center", justifyContent: "center", gap: 12, paddingVertical: 64, paddingHorizontal: 16 },
  emptyTile: { width: 64, height: 64, alignItems: "center", justifyContent: "center", marginBottom: 8 },
  group: { flexDirection: "row", alignItems: "baseline", gap: 8, marginBottom: 12 },
  groupGap: { marginTop: 16 },
  cardWrap: { paddingBottom: 16 },
});
