import { FlashList } from "@shopify/flash-list";
import { router } from "expo-router";
import { useCallback, useState } from "react";
import { RefreshControl, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import type { UserTemplate } from "@contracts";

import { errorMessage } from "@/api/errors";
import {
  CollectionEmpty,
  CollectionHeader,
  CollectionLoading,
  CollectionNotice,
  CollectionSearchBox,
  CollectionSearchEmpty,
} from "@/components/collections/parts";
import { ConfirmSheet } from "@/components/collections/ConfirmSheet";
import { collectionView, nextEverHadItems, showSearchBox } from "@/hooks/search-model";
import { useSearchQuery } from "@/hooks/use-search-query";
import { showToast } from "@/stores/toast";
import { TEMPLATES_COPY } from "@/templates/copy";
import { templateHref } from "@/templates/hrefs";
import { templateDeleteCopy } from "@/templates/templates-model";
import { useDeleteTemplate, useTemplates } from "@/templates/use-templates";
import { useTheme } from "@/theme/ThemeProvider";

import { CreateTemplateSheet } from "./CreateTemplateSheet";
import { TemplateCard } from "./TemplateCard";

const keyExtractor = (t: UserTemplate) => t.template_id;

/**
 * `/templates` — «قوالبي» (web /templates/mine → MyTemplatesGrid, phone
 * layout: one column). The user's own قوالب first, then the shared ones (API
 * order). «قالب جديد» opens the create sheet; a card opens the editor; its
 * corner trash deletes a قالب خاص or hides a قالب عام (confirmed). The search
 * box (title + body, BM25, 3+ characters) appears once there is something to
 * search and then stays.
 */
export function MyTemplatesScreen() {
  const { colours } = useTheme();
  const insets = useSafeAreaInsets();
  const search = useSearchQuery();
  const list = useTemplates(search.query);
  const remove = useDeleteTemplate();
  const templates = list.data?.templates ?? [];

  const [creating, setCreating] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<UserTemplate | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  // The confirm keeps its copy while it slides away.
  const [shownDelete, setShownDelete] = useState<UserTemplate | null>(null);
  if (pendingDelete !== null && pendingDelete !== shownDelete) setShownDelete(pendingDelete);
  const deleteCopy = shownDelete ? templateDeleteCopy(shownDelete) : null;

  // The box's latch (adjusted during render, no effect pass).
  const [everHad, setEverHad] = useState(false);
  if (nextEverHadItems(everHad, templates.length) !== everHad) setEverHad(true);
  const searchVisible = showSearchBox(everHad, search.isSearching);

  const open = useCallback((t: UserTemplate) => router.push(templateHref(t.template_id)), []);
  const requestDelete = useCallback((t: UserTemplate) => setPendingDelete(t), []);

  // Web: the dialog closes at once and the card leaves the list on success.
  const confirmDelete = () => {
    if (!pendingDelete) return;
    remove.mutate(pendingDelete.template_id, { onError: (err) => showToast(errorMessage(err)) });
    setPendingDelete(null);
  };

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await list.refetch();
    } finally {
      setRefreshing(false);
    }
  }, [list]);

  const view = collectionView({ isLoading: list.isPending, isError: list.isError, count: templates.length, isSearching: search.isSearching });

  const header = (
    <View>
      <CollectionHeader
        icon="template"
        subtitle={TEMPLATES_COPY.pageSubtitle}
        actionLabel={TEMPLATES_COPY.newTemplate}
        onAction={() => setCreating(true)}
        actionTestID="templates-new"
      />
      {searchVisible ? (
        <CollectionSearchBox
          value={search.value}
          onChange={search.setValue}
          placeholder={TEMPLATES_COPY.searchPlaceholder}
          accessibilityLabel={TEMPLATES_COPY.searchA11y}
          pending={search.isSearching && list.isFetching}
          testID="templates-search"
        />
      ) : null}
    </View>
  );

  const empty =
    view === "loading" ? (
      <CollectionLoading />
    ) : view === "error" ? (
      <CollectionNotice text={TEMPLATES_COPY.loadError} testID="templates-error" />
    ) : view === "search-empty" ? (
      <CollectionSearchEmpty testID="templates-search-empty" />
    ) : view === "empty" ? (
      <CollectionEmpty icon="template" title={TEMPLATES_COPY.emptyTitle} hint={TEMPLATES_COPY.emptyHint} testID="templates-empty" />
    ) : null;


  return (
    <View style={[styles.root, { backgroundColor: colours.canvas }]}>
      <FlashList
        data={view === "list" ? templates : []}
        keyExtractor={keyExtractor}
        renderItem={({ item }) => <TemplateCard template={item} onOpen={open} onRequestDelete={requestDelete} />}
        ListHeaderComponent={header}
        ListEmptyComponent={empty}
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        refreshControl={
          <RefreshControl refreshing={refreshing} onRefresh={() => void onRefresh()} tintColor={colours.primary} colors={[colours.primary]} />
        }
        contentContainerStyle={{ paddingHorizontal: 16, paddingTop: 16, paddingBottom: 32 + insets.bottom }}
        testID="templates-list"
      />
      <CreateTemplateSheet visible={creating} onClose={() => setCreating(false)} />
      <ConfirmSheet
        visible={pendingDelete !== null}
        title={deleteCopy?.title ?? ""}
        body={deleteCopy?.body ?? ""}
        confirmLabel={deleteCopy?.confirm ?? ""}
        cancelLabel={TEMPLATES_COPY.cancel}
        onConfirm={confirmDelete}
        onClose={() => setPendingDelete(null)}
        testID="template-delete-sheet"
      />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
});
