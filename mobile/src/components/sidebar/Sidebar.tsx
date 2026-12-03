import { FlashList } from "@shopify/flash-list";
import { router, useIsFocused } from "expo-router";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  BackHandler,
  Pressable,
  RefreshControl,
  StyleSheet,
  TextInput,
  useWindowDimensions,
  View,
} from "react-native";
import { KeyboardController } from "react-native-keyboard-controller";
import Animated, { useAnimatedStyle, useSharedValue, withTiming } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { scheduleOnRN } from "react-native-worklets";

import type { ConversationSummary } from "@contracts";

import { errorMessage } from "@/api/errors";
import { useSession } from "@/auth/session-store";
import { BLOGS_COPY } from "@/blogs/copy";
import { blogsHref } from "@/blogs/hrefs";
import { useConversationsIndex, useSearchConversations } from "@/chat/use-conversations";
import { AppText } from "@/components/AppText";
import { BrandLockup } from "@/components/BrandLockup";
import { Button } from "@/components/Button";
import { ConversationMenu } from "@/components/chat/ConversationMenu";
import { ConversationRow } from "@/components/chat/ConversationRow";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Icon, type IconName } from "@/components/Icon";
import { IconButton } from "@/components/IconButton";
import { UpdateBanner } from "@/components/UpdateBanner";
import { FILES_COPY } from "@/files/copy";
import { filesHref } from "@/files/hrefs";
import { useFilesEnabled } from "@/files/use-files";
import { useDebouncedValue } from "@/hooks/use-debounced-value";
import { TEMPLATES_COPY } from "@/templates/copy";
import { templatesHref } from "@/templates/hrefs";
import { fontFamilyFor } from "@/theme/fonts";
import { useTheme } from "@/theme/ThemeProvider";
import { typeVariants } from "@/theme/typography";

// The sidebar — the web's Sidebar (SidebarHeader · «محادثة جديدة» ·
// «المحادثات» · SidebarFooter) as a full-page layer over the chat. It slides in
// from the right (the start side), where the chat header's «☰» sits.
//
// A view inside the chat screen, NOT a RN Modal: a Modal re-syncs the keyboard
// on Android and throws the chat list around (ChatScreen, QA F3), and it draws
// above the navigator, so «الإعدادات» pushed from here would open behind it.
//
// The list keeps what the old home screen had: search (300 ms debounce →
// server search over titles + message text), «الكل / المميّزة», infinite
// scroll, pull-to-refresh, long-press menu. The nav rows under «محادثة جديدة»
// follow the web Sidebar NavItems in order: «الملفات» (my_files.md, only while
// the feature is on for this user — `useFilesEnabled`), then «قوالبي» and
// «مدوناتي» (always; relabelled «القوالب» / «المدونات» while «الملفات» is on,
// as on the web). The web's «المحادثات» row (/chats) has no app screen — the
// list below is it — and «مكتبتي» is not in the app yet.

const SEARCH_DEBOUNCE_MS = 300;
const SLIDE_MS = 220;

type Filter = "all" | "starred";

const keyExtractor = (c: ConversationSummary) => c.conversation_id;

export interface SidebarProps {
  open: boolean;
  onClose: () => void;
  /** The conversation on screen (`null` on «محادثة جديدة»). */
  activeConversationId: string | null;
}

export function Sidebar({ open, onClose, activeConversationId }: SidebarProps) {
  const { width } = useWindowDimensions();
  // Mounted from the first open until the closing slide ends, so a closed
  // sidebar costs the chat nothing (no list, no queries).
  const [mounted, setMounted] = useState(open);
  if (open && !mounted) setMounted(true);

  // 0 = on screen, 1 = fully off to the right. Physical on purpose: transforms
  // are never mirrored by the layout direction.
  const offset = useSharedValue(1);
  useEffect(() => {
    if (!mounted) return;
    if (open) {
      offset.set(withTiming(0, { duration: SLIDE_MS }));
      return;
    }
    offset.set(
      withTiming(1, { duration: SLIDE_MS }, (finished) => {
        if (finished) scheduleOnRN(setMounted, false);
      }),
    );
  }, [open, mounted, offset]);

  const slide = useAnimatedStyle(() => ({ transform: [{ translateX: offset.get() * width }] }));

  // Android back closes the sidebar before it leaves the chat — only while the
  // chat is the focused screen: with «الإعدادات» pushed on top, back belongs to
  // that screen and returns to the still-open sidebar.
  const focused = useIsFocused();
  useEffect(() => {
    if (open) void KeyboardController.dismiss();
  }, [open]);
  useEffect(() => {
    if (!open || !focused) return undefined;
    const sub = BackHandler.addEventListener("hardwareBackPress", () => {
      onClose();
      return true;
    });
    return () => sub.remove();
  }, [open, focused, onClose]);

  if (!mounted) return null;
  return (
    <Animated.View
      style={[StyleSheet.absoluteFill, styles.layer, slide]}
      pointerEvents={open ? "auto" : "none"}
      accessibilityViewIsModal={open}
      testID="sidebar"
    >
      <SidebarBody onClose={onClose} activeConversationId={activeConversationId} />
    </Animated.View>
  );
}

function SidebarBody({ onClose, activeConversationId }: Omit<SidebarProps, "open">) {
  const { colours, radius } = useTheme();
  const insets = useSafeAreaInsets();
  const user = useSession((s) => s.user);
  const filesOn = useFilesEnabled();
  const displayName = user?.call_name?.trim() || user?.full_name_ar?.trim() || user?.email || "مستخدم";
  const initial = Array.from(displayName)[0]?.toUpperCase() ?? "ر";

  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const q = useDebouncedValue(query, SEARCH_DEBOUNCE_MS).trim();
  const starred = filter === "starred";

  const index = useConversationsIndex({ starred });
  const search = useSearchConversations(q, { starred });
  const active = q ? search : index;
  const rows = useMemo(() => active.data?.pages.flatMap((p) => p.conversations) ?? [], [active.data]);

  const [menuFor, setMenuFor] = useState<ConversationSummary | null>(null);
  const menuForId = useRef<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const newChat = useCallback(() => {
    if (activeConversationId === null) onClose();
    else router.replace("/c/new");
  }, [activeConversationId, onClose]);

  // Opening a conversation REPLACES the chat screen (the stack keeps one chat),
  // which also takes this sidebar away with the screen it belongs to.
  const openConversation = useCallback(
    (c: ConversationSummary) => {
      if (c.conversation_id === activeConversationId) onClose();
      else router.replace({ pathname: "/c/[id]", params: { id: c.conversation_id } });
    },
    [activeConversationId, onClose],
  );
  const openMenu = useCallback((c: ConversationSummary) => {
    menuForId.current = c.conversation_id;
    setMenuFor(c);
  }, []);
  const renderItem = useCallback(
    ({ item }: { item: ConversationSummary }) => (
      <ConversationRow conversation={item} onPress={openConversation} onLongPress={openMenu} />
    ),
    [openConversation, openMenu],
  );

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await active.refetch();
    } finally {
      setRefreshing(false);
    }
  }, [active]);
  const onEndReached = useCallback(() => {
    if (active.hasNextPage && !active.isFetchingNextPage) void active.fetchNextPage();
  }, [active]);

  const loading = active.isPending;
  const hardError = active.isError && !active.data ? errorMessage(active.error) : null;
  const staleError = active.isError && !!active.data;

  return (
    <View style={[styles.root, { backgroundColor: colours.surface1, paddingTop: insets.top }]}>
      {/* Web SidebarHeader: the user's initial + the brand; the collapse button closes. */}
      <View style={[styles.header, { borderBottomColor: colours.border }]}>
        <View style={[styles.avatar, { backgroundColor: colours.primary }]}>
          <AppText variant="base" weight={600} tone="onPrimary" align="center">
            {initial}
          </AppText>
        </View>
        <View style={styles.brand}>
          <BrandLockup height={28} />
        </View>
        <IconButton icon="close" label="إغلاق الشريط الجانبي" onPress={onClose} testID="sidebar-close" />
      </View>

      <View style={styles.top}>
        <UpdateBanner />
        <Pressable
          testID="sidebar-new-chat"
          accessibilityRole="button"
          onPress={newChat}
          style={({ pressed }) => [
            styles.newChat,
            { borderColor: colours.primary, borderRadius: radius.xl, opacity: pressed ? 0.6 : 1 },
          ]}
        >
          <Icon name="newChat" size={18} colour={colours.primary} />
          <AppText variant="base" weight={600} tone="link">
            محادثة جديدة
          </AppText>
        </Pressable>

        <View>
          {filesOn ? (
            <NavRow icon="files" label={FILES_COPY.sidebarFiles} onPress={() => router.push(filesHref())} testID="sidebar-nav-files" />
          ) : null}
          <NavRow
            icon="template"
            label={filesOn ? TEMPLATES_COPY.sidebarFilesOn : TEMPLATES_COPY.sidebar}
            onPress={() => router.push(templatesHref())}
            testID="sidebar-nav-templates"
          />
          <NavRow
            icon="blog"
            label={filesOn ? BLOGS_COPY.sidebarFilesOn : BLOGS_COPY.sidebar}
            onPress={() => router.push(blogsHref())}
            testID="sidebar-nav-blogs"
          />
        </View>

        <AppText variant="sm" weight={600} tone="muted" style={styles.sectionTitle}>
          المحادثات
        </AppText>
        <View style={[styles.search, { backgroundColor: colours.surface2, borderRadius: radius.xl }]}>
          <Icon name="search" size={18} colour={colours.textMuted} />
          <TextInput
            testID="sidebar-search"
            value={query}
            onChangeText={setQuery}
            placeholder="ابحث في المحادثات"
            placeholderTextColor={colours.textSubtle}
            returnKeyType="search"
            autoCorrect={false}
            accessibilityLabel="ابحث في المحادثات"
            style={[styles.searchInput, typeVariants.base, { fontFamily: fontFamilyFor[400], color: colours.textPrimary }]}
          />
          {query ? (
            <Pressable accessibilityRole="button" accessibilityLabel="مسح البحث" hitSlop={10} onPress={() => setQuery("")}>
              <Icon name="close" size={16} colour={colours.textMuted} />
            </Pressable>
          ) : null}
        </View>
        <View style={[styles.tabs, { backgroundColor: colours.surface2, borderRadius: radius.xl }]} accessibilityRole="tablist">
          {(
            [
              { key: "all", label: "الكل" },
              { key: "starred", label: "المميّزة" },
            ] as const
          ).map((t) => {
            const selected = filter === t.key;
            return (
              <Pressable
                key={t.key}
                testID={`sidebar-filter-${t.key}`}
                accessibilityRole="tab"
                accessibilityState={{ selected }}
                onPress={() => setFilter(t.key)}
                style={[styles.tab, { borderRadius: radius.default, backgroundColor: selected ? colours.surface1 : "transparent" }]}
              >
                <AppText variant="sm" weight={selected ? 600 : 400} tone={selected ? "primary" : "muted"} align="center">
                  {t.label}
                </AppText>
              </Pressable>
            );
          })}
        </View>
        {staleError ? <ErrorBanner tone="info" message="تعذّر التحديث — تُعرض آخر نسخة محفوظة" /> : null}
      </View>

      <View style={styles.list}>
        {loading ? (
          <View style={styles.centre}>
            <ActivityIndicator color={colours.primary} />
          </View>
        ) : hardError ? (
          <View style={styles.centre}>
            <ErrorBanner message={hardError} />
            <Button label="إعادة المحاولة" variant="secondary" onPress={() => void active.refetch()} />
          </View>
        ) : (
          <FlashList
            data={rows}
            renderItem={renderItem}
            keyExtractor={keyExtractor}
            onEndReached={onEndReached}
            onEndReachedThreshold={0.5}
            keyboardShouldPersistTaps="handled"
            keyboardDismissMode="on-drag"
            refreshControl={
              <RefreshControl refreshing={refreshing} onRefresh={() => void onRefresh()} tintColor={colours.primary} colors={[colours.primary]} />
            }
            ListEmptyComponent={
              <AppText variant="base" tone="muted" align="center" style={styles.emptyLine} testID="sidebar-empty">
                {q
                  ? "لا توجد نتائج مطابقة"
                  : starred
                    ? "لا توجد محادثات مميّزة بعد — اضغط مطولاً على محادثة لتمييزها"
                    : "لا توجد محادثات بعد — ابدأ محادثة جديدة للتحدث مع ريحان"}
              </AppText>
            }
            ListFooterComponent={active.isFetchingNextPage ? <ActivityIndicator style={styles.more} color={colours.textMuted} /> : null}
            contentContainerStyle={styles.listContent}
          />
        )}
      </View>

      {/* Web SidebarFooter: who is signed in + the settings gear. */}
      <View style={[styles.footer, { borderTopColor: colours.border, paddingBottom: insets.bottom + 8 }]}>
        <View style={[styles.userIcon, { backgroundColor: colours.surface2 }]}>
          <Icon name="user" size={16} colour={colours.textMuted} />
        </View>
        <AppText variant="sm" weight={600} numberOfLines={1} style={styles.userName}>
          {displayName}
        </AppText>
        <IconButton icon="settings" label="الإعدادات" onPress={() => router.push("/settings")} testID="sidebar-settings" />
      </View>

      <ConversationMenu
        conversation={menuFor}
        onClose={() => setMenuFor(null)}
        onDeleted={() => {
          if (menuForId.current === activeConversationId) router.replace("/c/new");
        }}
        testID="sidebar-conversation-menu"
      />
    </View>
  );
}

/** One web Sidebar NavItem: icon + label, a quiet row (44 pt target). */
function NavRow({ icon, label, onPress, testID }: { icon: IconName; label: string; onPress: () => void; testID: string }) {
  const { colours, radius } = useTheme();
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={label}
      onPress={onPress}
      style={({ pressed }) => [styles.navRow, { borderRadius: radius.default, backgroundColor: pressed ? colours.surface2 : "transparent" }]}
    >
      <Icon name={icon} size={18} colour={colours.textMuted} />
      <AppText variant="base" tone="muted" numberOfLines={1} style={styles.navLabel}>
        {label}
      </AppText>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  layer: { zIndex: 20, elevation: 20 },
  root: { flex: 1, direction: "rtl" },
  header: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    minHeight: 56,
    paddingStart: 16,
    paddingEnd: 6,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  avatar: { width: 36, height: 36, borderRadius: 18, alignItems: "center", justifyContent: "center" },
  brand: { flex: 1 },
  top: { paddingHorizontal: 16, paddingTop: 12, paddingBottom: 4, gap: 10 },
  newChat: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    minHeight: 48,
    paddingHorizontal: 14,
    borderWidth: 1,
  },
  // Web NavItem: icon + label, a quiet row (44 pt target on the phone).
  navRow: { flexDirection: "row", alignItems: "center", gap: 10, minHeight: 44, paddingHorizontal: 14 },
  navLabel: { flex: 1 },
  sectionTitle: { marginTop: 6 },
  search: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 12, minHeight: 44 },
  searchInput: { flex: 1, paddingVertical: 8, textAlign: "right", writingDirection: "rtl" },
  tabs: { flexDirection: "row", padding: 3, gap: 3 },
  tab: { flex: 1, paddingVertical: 6 },
  list: { flex: 1 },
  centre: { flex: 1, justifyContent: "center", padding: 24, gap: 12 },
  listContent: { paddingVertical: 8 },
  more: { paddingVertical: 16 },
  emptyLine: { paddingHorizontal: 24, paddingTop: 48 },
  footer: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingTop: 8,
    paddingStart: 16,
    paddingEnd: 6,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  userIcon: { width: 36, height: 36, borderRadius: 18, alignItems: "center", justifyContent: "center" },
  userName: { flex: 1 },
});
