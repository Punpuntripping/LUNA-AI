import { FlashList } from "@shopify/flash-list";
import { router } from "expo-router";
import { useCallback, useState } from "react";
import { RefreshControl, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import type { MyBlogItem } from "@contracts";

import { BLOGS_COPY } from "@/blogs/copy";
import { blogHref } from "@/blogs/hrefs";
import { useMyBlogs } from "@/blogs/use-my-blogs";
import {
  CollectionEmpty,
  CollectionHeader,
  CollectionLoading,
  CollectionNotice,
  CollectionSearchBox,
  CollectionSearchEmpty,
} from "@/components/collections/parts";
import { collectionView, nextEverHadItems, showSearchBox } from "@/hooks/search-model";
import { useSearchQuery } from "@/hooks/use-search-query";
import { useTheme } from "@/theme/ThemeProvider";

import { BlogCard } from "./BlogCard";
import { ImportBlogSheet } from "./ImportBlogSheet";

const keyExtractor = (p: MyBlogItem) => p.token;

/**
 * `/blogs` — «مدوناتي» (web /blogs/mine → MyBlogsGrid, phone layout: one
 * column). Posts saved with «حفظ كمدونة» or added by link, newest first; a
 * card opens the management view. «إضافة برابط» opens the import sheet. The
 * search box (title + body, BM25, 3+ characters) appears once there is
 * something to search and then stays.
 */
export function MyBlogsScreen() {
  const { colours } = useTheme();
  const insets = useSafeAreaInsets();
  const search = useSearchQuery();
  const list = useMyBlogs(search.query);
  const posts = list.data?.posts ?? [];

  const [importing, setImporting] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  // The box's latch (adjusted during render, no effect pass).
  const [everHad, setEverHad] = useState(false);
  if (nextEverHadItems(everHad, posts.length) !== everHad) setEverHad(true);
  const searchVisible = showSearchBox(everHad, search.isSearching);

  const open = useCallback((p: MyBlogItem) => router.push(blogHref(p.token)), []);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await list.refetch();
    } finally {
      setRefreshing(false);
    }
  }, [list]);

  const view = collectionView({ isLoading: list.isPending, isError: list.isError, count: posts.length, isSearching: search.isSearching });

  const header = (
    <View>
      <CollectionHeader
        icon="blog"
        subtitle={BLOGS_COPY.pageSubtitle}
        actionLabel={BLOGS_COPY.addByLink}
        onAction={() => setImporting(true)}
        actionTestID="blogs-import"
      />
      {searchVisible ? (
        <CollectionSearchBox
          value={search.value}
          onChange={search.setValue}
          placeholder={BLOGS_COPY.searchPlaceholder}
          accessibilityLabel={BLOGS_COPY.searchA11y}
          pending={search.isSearching && list.isFetching}
          testID="blogs-search"
        />
      ) : null}
    </View>
  );

  const empty =
    view === "loading" ? (
      <CollectionLoading />
    ) : view === "error" ? (
      <CollectionNotice text={BLOGS_COPY.loadError} testID="blogs-error" />
    ) : view === "search-empty" ? (
      <CollectionSearchEmpty testID="blogs-search-empty" />
    ) : view === "empty" ? (
      <CollectionEmpty icon="blog" title={BLOGS_COPY.emptyTitle} hint={BLOGS_COPY.emptyHint} testID="blogs-empty" />
    ) : null;

  return (
    <View style={[styles.root, { backgroundColor: colours.canvas }]}>
      <FlashList
        data={view === "list" ? posts : []}
        keyExtractor={keyExtractor}
        renderItem={({ item }) => <BlogCard post={item} onOpen={open} />}
        ListHeaderComponent={header}
        ListEmptyComponent={empty}
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        refreshControl={
          <RefreshControl refreshing={refreshing} onRefresh={() => void onRefresh()} tintColor={colours.primary} colors={[colours.primary]} />
        }
        contentContainerStyle={{ paddingHorizontal: 16, paddingTop: 16, paddingBottom: 32 + insets.bottom }}
        testID="blogs-list"
      />
      <ImportBlogSheet visible={importing} onClose={() => setImporting(false)} />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
});
