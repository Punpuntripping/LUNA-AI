import { FlashList } from "@shopify/flash-list";
import { router } from "expo-router";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ActivityIndicator, Pressable, RefreshControl, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import type { WorkspaceItem, WorkspaceItemKind } from "@contracts";

import { errorMessage } from "@/api/errors";
import { useConversationDetail } from "@/chat/use-conversations";
import { ActionSheet, type SheetAction } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { ActionChip } from "@/components/artifact/ActionChip";
import { DEMO_DISABLED_HINT } from "@/components/artifact/action-bar";
import { paneSplit, tabA11yLabel, type PaneTab } from "@/components/files/files-model";
import { PaneFileList } from "@/components/files/PaneFileList";
import { PaneFilesTab } from "@/components/files/angles/PaneFilesTab";
import { Icon } from "@/components/Icon";
import { StackHeader } from "@/components/StackHeader";
import { FILES_COPY } from "@/files/copy";
import { useFilesStatus } from "@/files/use-files";
import { showToast } from "@/stores/toast";
import { useTheme } from "@/theme/ThemeProvider";

import { workspaceItemHref, type WorkspaceOpen } from "./hrefs";
import { useConversationWorkspace, useCreateWorkspaceItem } from "./use-workspace";
import { WorkspaceCard } from "./WorkspaceCard";
import {
  ADD_ITEM_LABEL,
  EMPTY_LIST_TEXT,
  groupItems,
  hiddenCount,
  toggleHiddenLabel,
  visibleItems,
  workspacePaneTitle,
} from "./workspace-model";

type Row =
  | { type: "toggle"; key: string }
  | { type: "group"; key: string; kind: WorkspaceItemKind; label: string; count: number; collapsed: boolean }
  | { type: "card"; key: string; item: WorkspaceItem };

/**
 * «العناصر» of one conversation (plan 05 §W1) — the web WorkspacePane list
 * mode: items grouped by kind in the web's order (collapsible headings with a
 * count), each card with «WI-n», its kind/subtype pill and age; items the user
 * hid from ريحان are left out behind «عرض العناصر المخفية (n)»; pull to
 * refresh; «إضافة عنصر» (ملاحظة · مراجع) at the bottom — rendered disabled on
 * the demo conversation. The stream's `workspace_item_*` events refresh the
 * list through the shared query key (W4).
 *
 * «الملفات» on for this user (`useFilesStatus`, my_files.md §3.1): titled
 * «المخرجات», with two tabs and their counts — «العناصر» (every other kind,
 * grouped as before) and «الملفات» (the attachments as file cards, newest
 * first; the «النصوص المثبّتة» card above them with `pinnedTexts`; the
 * «الخيوط» switch when the conversation has maps — `PaneFilesTab`). The tab is
 * kept while an item is open on top (coming back from a file keeps «الملفات»).
 * «إضافة عنصر» stays on «العناصر»: the web's «إضافة ملف» options (رفع ملف ·
 * ربط من مستندات القضية) have no app counterpart. Off: none of this renders.
 *
 * `open` (the «افتح المصادر» list under an answer, `workspaceHref`): start on
 * «الملفات», on its «الخيوط» view, and/or push one file on top once — back
 * from it lands on «الملفات», like the web pane's file view.
 */
export function WorkspaceScreen({ conversationId, open }: { conversationId: string; open?: WorkspaceOpen }) {
  const { colours, radius } = useTheme();
  const insets = useSafeAreaInsets();
  const list = useConversationWorkspace(conversationId);
  const detail = useConversationDetail(conversationId);
  const isDemo = detail.data?.is_demo === true;
  const create = useCreateWorkspaceItem(conversationId);
  // On for THIS user only; loading or a failed status call keeps the screen as it was.
  const { enabled: filesOn, pinnedTexts: pinnedInFiles } = useFilesStatus();
  const [tab, setTab] = useState<PaneTab>(open?.tab === "files" ? "files" : "items");
  const onFilesTab = filesOn && tab === "files";

  // The file the list asked for, opened once on top of this screen.
  const openFile = open?.item;
  const openedFile = useRef(false);
  useEffect(() => {
    if (!openFile || openedFile.current) return;
    openedFile.current = true;
    router.push(workspaceItemHref(openFile));
  }, [openFile]);

  const [showHidden, setShowHidden] = useState(false);
  const [collapsed, setCollapsed] = useState<ReadonlySet<WorkspaceItemKind>>(new Set());
  const [addOpen, setAddOpen] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const all = useMemo(() => list.data?.items ?? [], [list.data]);
  const split = useMemo(() => paneSplit(all, pinnedInFiles), [all, pinnedInFiles]);
  // «العناصر» = every kind but the files when «الملفات» is on.
  const listed = filesOn ? split.otherItems : all;
  const hidden = hiddenCount(listed);
  const shownItems = useMemo(() => visibleItems(listed, showHidden || hidden === 0), [listed, showHidden, hidden]);

  const rows = useMemo<Row[]>(() => {
    const out: Row[] = [];
    if (hidden > 0) out.push({ type: "toggle", key: "toggle" });
    for (const g of groupItems(shownItems)) {
      const isCollapsed = collapsed.has(g.kind);
      out.push({ type: "group", key: `g-${g.kind}`, kind: g.kind, label: g.label, count: g.items.length, collapsed: isCollapsed });
      if (!isCollapsed) for (const item of g.items) out.push({ type: "card", key: item.item_id, item });
    }
    return out;
  }, [shownItems, collapsed, hidden]);

  const toggleGroup = useCallback((kind: WorkspaceItemKind) => {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });
  }, []);

  const openItem = useCallback((item: WorkspaceItem) => router.push(workspaceItemHref(item.item_id)), []);
  const openItemId = useCallback((itemId: string) => router.push(workspaceItemHref(itemId)), []);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await list.refetch();
    } finally {
      setRefreshing(false);
    }
  }, [list]);

  const add = (kind: "note" | "references") =>
    create.mutate(kind, {
      onSuccess: (created) => router.push(workspaceItemHref(created.item_id)),
      onError: (err) => showToast(errorMessage(err)),
    });
  const addActions: SheetAction[] = [
    { key: "note", label: "ملاحظة", icon: "draft", onPress: () => add("note") },
    { key: "references", label: "مراجع (قيد التطوير)", icon: "open", onPress: () => add("references") },
  ];

  const leave = () => {
    if (router.canGoBack()) router.back();
    else router.replace("/");
  };

  const renderItem = ({ item: row }: { item: Row }) => {
    switch (row.type) {
      case "toggle":
        return (
          <Pressable
            testID="wi-toggle-hidden"
            accessibilityRole="button"
            accessibilityState={{ expanded: showHidden }}
            onPress={() => setShowHidden((v) => !v)}
            style={({ pressed }) => [styles.toggle, { backgroundColor: pressed ? colours.surface2 : "transparent", borderRadius: radius.md }]}
          >
            <Icon name={showHidden ? "hide" : "preview"} size={16} colour={colours.primary} />
            <AppText variant="sm" tone="link" style={styles.flex}>
              {toggleHiddenLabel(showHidden, hidden)}
            </AppText>
          </Pressable>
        );
      case "group":
        return (
          <Pressable
            testID={`wi-group-${row.kind}`}
            accessibilityRole="button"
            accessibilityState={{ expanded: !row.collapsed }}
            accessibilityLabel={`${row.label} (${row.count})`}
            onPress={() => toggleGroup(row.kind)}
            style={({ pressed }) => [styles.group, { backgroundColor: pressed ? colours.surface2 : "transparent", borderRadius: radius.md }]}
          >
            {/* Collapsed: the chevron points to the inline end (web ChevronLeft in RTL). */}
            <View style={row.collapsed ? styles.chevronCollapsed : undefined}>
              <Icon name="chevronDown" size={14} colour={colours.textMuted} />
            </View>
            <AppText variant="xs" weight={600} tone="muted" style={styles.flex}>
              {row.label}
            </AppText>
            <AppText variant="xs" tone="muted">
              {String(row.count)}
            </AppText>
          </Pressable>
        );
      case "card":
        return (
          <View style={styles.cardWrap}>
            <WorkspaceCard item={row.item} onPress={openItem} />
          </View>
        );
    }
  };

  const refreshControl = (
    <RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={colours.primary} colors={[colours.primary]} />
  );

  let content;
  if (onFilesTab && !(list.isError && all.length === 0)) {
    content = (
      <PaneFilesTab conversationId={conversationId} initialView={open?.view === "angles" ? "angles" : undefined}>
        <PaneFileList
          conversationId={conversationId}
          items={list.data ? split.fileItems : undefined}
          pinnedItems={split.pinnedItems}
          isLoading={list.isPending}
          onOpen={openItemId}
          refreshControl={refreshControl}
        />
      </PaneFilesTab>
    );
  } else if (list.isPending) {
    content = (
      <View style={styles.centre}>
        <ActivityIndicator color={colours.primary} />
      </View>
    );
  } else if (list.isError && all.length === 0) {
    content = (
      <View style={styles.centre}>
        <AppText variant="sm" tone="muted" align="center">
          {errorMessage(list.error)}
        </AppText>
        <ActionChip label="إعادة المحاولة" onPress={() => void list.refetch()} />
      </View>
    );
  } else {
    content = (
      <FlashList
        data={rows}
        keyExtractor={(row) => row.key}
        getItemType={(row) => row.type}
        renderItem={renderItem}
        contentContainerStyle={styles.listContent}
        refreshControl={refreshControl}
        ListEmptyComponent={
          <View style={styles.empty} testID="wi-empty">
            <Icon name="template" size={36} colour={colours.textSubtle} />
            <AppText variant="sm" tone="muted" align="center">
              {EMPTY_LIST_TEXT}
            </AppText>
          </View>
        }
        testID="wi-list"
      />
    );
  }

  return (
    <View style={[styles.root, { backgroundColor: colours.canvas }]}>
      <StackHeader title={workspacePaneTitle(filesOn)} onBack={leave} />
      {filesOn ? (
        <PaneTabs
          tab={tab}
          onChange={setTab}
          itemsCount={list.data ? split.otherItems.length : undefined}
          filesCount={list.data ? split.fileItems.length : undefined}
        />
      ) : null}
      <View style={styles.flex}>{content}</View>
      {onFilesTab ? (
        <View style={{ height: insets.bottom }} />
      ) : (
        <View style={[styles.footer, { borderTopColor: colours.border, paddingBottom: insets.bottom + 8 }]}>
          <Pressable
            testID="wi-add"
            accessibilityRole="button"
            accessibilityLabel={ADD_ITEM_LABEL}
            accessibilityHint={isDemo ? DEMO_DISABLED_HINT : undefined}
            accessibilityState={{ disabled: isDemo || create.isPending, busy: create.isPending }}
            disabled={create.isPending}
            onPress={() => (isDemo ? showToast(DEMO_DISABLED_HINT) : setAddOpen(true))}
            style={({ pressed }) => [
              styles.addButton,
              {
                borderColor: colours.borderStrong,
                backgroundColor: pressed ? colours.surface2 : colours.surface1,
                borderRadius: radius.full,
                opacity: isDemo ? 0.45 : 1,
              },
            ]}
          >
            {/* The label spans the button (flex: 1, centred) between two equal
                slots, never shrink-wrapped: Android re-used a short measurement
                at font scale 1.3 and wrapped «عنصر» onto a clipped second line
                (QA F3, same cause as Button.tsx). Grows instead of clipping. */}
            <View style={styles.addSlot}>
              {create.isPending ? (
                <ActivityIndicator size="small" color={colours.textMuted} />
              ) : (
                <Icon name="plus" size={16} colour={colours.textPrimary} />
              )}
            </View>
            <AppText variant="sm" weight={500} align="center" style={styles.flex}>
              {ADD_ITEM_LABEL}
            </AppText>
            <View style={styles.addSlot} />
          </Pressable>
        </View>
      )}
      <ActionSheet
        visible={addOpen}
        onClose={() => setAddOpen(false)}
        title={ADD_ITEM_LABEL}
        actions={addActions}
        testID="wi-add-sheet"
      />
    </View>
  );
}

/** «العناصر n» | «الملفات n» — web WorkspacePane `TabsList` (two equal
 *  halves, the count muted beside the label; `undefined` while unknown). */
function PaneTabs({
  tab,
  onChange,
  itemsCount,
  filesCount,
}: {
  tab: PaneTab;
  onChange: (tab: PaneTab) => void;
  itemsCount: number | undefined;
  filesCount: number | undefined;
}) {
  const { colours, radius, shadows } = useTheme();
  const tabs: { key: PaneTab; label: string; count: number | undefined }[] = [
    { key: "items", label: FILES_COPY.paneItemsTab, count: itemsCount },
    { key: "files", label: FILES_COPY.paneFilesTab, count: filesCount },
  ];
  return (
    <View style={[styles.tabsBar, { borderBottomColor: colours.border }]}>
      <View style={[styles.tabs, { backgroundColor: colours.surface2, borderRadius: radius.default }]} accessibilityRole="tablist">
        {tabs.map((t) => {
          const selected = tab === t.key;
          return (
            <Pressable
              key={t.key}
              testID={`wi-tab-${t.key}`}
              accessibilityRole="tab"
              accessibilityState={{ selected }}
              accessibilityLabel={tabA11yLabel(t.label, t.count)}
              onPress={() => onChange(t.key)}
              style={[
                styles.tab,
                { borderRadius: radius.md },
                selected && { backgroundColor: colours.canvas, boxShadow: shadows.shadowSm },
              ]}
            >
              <AppText variant="sm" weight={selected ? 600 : 500} tone={selected ? "primary" : "muted"}>
                {t.label}
              </AppText>
              {t.count !== undefined ? (
                <AppText variant="xs" tone="muted">
                  {String(t.count)}
                </AppText>
              ) : null}
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
  flex: { flex: 1 },
  centre: { flex: 1, alignItems: "center", justifyContent: "center", gap: 12, padding: 24 },
  listContent: { paddingHorizontal: 8, paddingTop: 8, paddingBottom: 16 },
  toggle: { flexDirection: "row", alignItems: "center", gap: 8, minHeight: 44, paddingHorizontal: 8 },
  group: { flexDirection: "row", alignItems: "center", gap: 8, minHeight: 40, paddingHorizontal: 8, marginTop: 4 },
  chevronCollapsed: { transform: [{ rotate: "90deg" }] },
  cardWrap: { paddingStart: 8, paddingBottom: 6 },
  empty: { alignItems: "center", gap: 12, paddingVertical: 64, paddingHorizontal: 24 },
  footer: { paddingHorizontal: 8, paddingTop: 8, borderTopWidth: StyleSheet.hairlineWidth },
  addButton: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    minHeight: 44,
    paddingHorizontal: 16,
    paddingVertical: 6,
    borderWidth: StyleSheet.hairlineWidth,
  },
  addSlot: { width: 20, alignItems: "center", justifyContent: "center" },
  tabsBar: { paddingHorizontal: 8, paddingVertical: 6, borderBottomWidth: StyleSheet.hairlineWidth },
  tabs: { flexDirection: "row", padding: 3, gap: 3 },
  tab: { flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 6, minHeight: 36 },
});
