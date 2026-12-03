import * as Clipboard from "expo-clipboard";
import * as Haptics from "expo-haptics";
import { router } from "expo-router";
import { useEffect, useMemo, useRef, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import type { BlogPostPublic } from "@contracts";

import { errorMessage } from "@/api/errors";
import { blogByline, blogReading, findMyPost, publicBlogUrl } from "@/blogs/blogs-model";
import { BLOGS_COPY } from "@/blogs/copy";
import { blogsHref } from "@/blogs/hrefs";
import { useMyBlogs, usePublicBlogPost, useUnpublishPost } from "@/blogs/use-my-blogs";
import { AppText } from "@/components/AppText";
import { AgentOutputDisclaimer } from "@/components/artifact/Disclaimer";
import { ReferenceCard } from "@/components/artifact/ReferenceCard";
import { Button } from "@/components/Button";
import { ConfirmSheet } from "@/components/collections/ConfirmSheet";
import { Pill } from "@/components/collections/parts";
import { Icon, type IconName } from "@/components/Icon";
import { Markdown } from "@/components/markdown/Markdown";
import { openInBrowser } from "@/components/source/exits";
import { chunkMarkdown } from "@/components/source/chunk-markdown";
import { WEB_URL } from "@/config/env";
import { formatDate } from "@/lib/format";
import { useTheme } from "@/theme/ThemeProvider";

/** Back to مدوناتي: the list underneath when there is one, else a fresh one. */
function backToMine(): void {
  if (router.canGoBack()) router.back();
  else router.replace(blogsHref());
}

/** A «تم النسخ» flash that resets after 1.5 s (web `setTimeout(…, 1500)`). */
function useCopiedFlash(): [boolean, (text: string) => Promise<void>] {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  const copy = async (text: string) => {
    try {
      await Clipboard.setStringAsync(text);
    } catch {
      return; // the page stays open; the user can copy by hand
    }
    Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => undefined);
    setCopied(true);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopied(false), 1500);
  };
  return [copied, copy];
}

/**
 * `/blogs/{token}` — one post of مدوناتي (web app/blogs/[token]): the
 * management row («نسخ الرابط» · «فتح الصفحة العامة» · «حذف» — the last only
 * for the user's own post), then the snapshot itself: the web's reading
 * surface (PublicAnswerView / BlogArticleView) drawn natively — the السؤال
 * card or the hero, the body, «المراجع», the notice. The public page opens in
 * the in-app browser. The stack header is the layout's («مدوناتي»).
 */
export function BlogPostScreen({ token }: { token: string }) {
  const { colours } = useTheme();
  const post = usePublicBlogPost(token);
  const mine = useMyBlogs();
  const item = findMyPost(mine.data, token);
  const unpublish = useUnpublishPost();
  const publicUrl = publicBlogUrl(WEB_URL, token);

  const [copiedLink, copyLink] = useCopiedFlash();
  const [confirming, setConfirming] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const confirmDelete = () => {
    if (!item) return;
    setActionError(null);
    unpublish.mutate(item.post_id, {
      onSuccess: () => {
        setConfirming(false);
        backToMine();
      },
      onError: (err) => {
        setActionError(errorMessage(err, BLOGS_COPY.deleteError));
        setConfirming(false);
      },
    });
  };

  if (post.isPending) {
    return (
      <View style={[styles.centre, { backgroundColor: colours.canvas }]}>
        <ActivityIndicator color={colours.textMuted} />
      </View>
    );
  }

  if (post.isError || !post.data) {
    return (
      <View style={[styles.centre, { backgroundColor: colours.canvas }]} testID="blog-not-found">
        <AppText variant="sm" weight={500} align="center">
          {BLOGS_COPY.notFoundTitle}
        </AppText>
        <AppText variant="sm" tone="muted" align="center">
          {BLOGS_COPY.notFoundBody}
        </AppText>
        <Button label={BLOGS_COPY.backToMine} variant="secondary" onPress={backToMine} />
      </View>
    );
  }

  return (
    <View style={[styles.root, { backgroundColor: colours.canvas }]}>
      <View style={[styles.toolbar, { borderBottomColor: colours.border, backgroundColor: colours.surface1 }]}>
        <View style={styles.toolbarRow}>
          <ToolButton
            icon={copiedLink ? "check" : "copy"}
            label={copiedLink ? BLOGS_COPY.copied : BLOGS_COPY.copyLink}
            onPress={() => void copyLink(publicUrl)}
            filled
            testID="blog-copy-link"
          />
          <ToolButton icon="link" label={BLOGS_COPY.openPublic} onPress={() => openInBrowser(publicUrl)} testID="blog-open-public" />
          {item ? (
            <View style={styles.toolbarEnd}>
              <ToolButton
                icon="trash"
                label={BLOGS_COPY.delete}
                destructive
                loading={unpublish.isPending}
                onPress={() => setConfirming(true)}
                testID="blog-delete"
              />
            </View>
          ) : null}
        </View>
        {actionError ? (
          <View style={[styles.actionError, { backgroundColor: colours.errorBg }]} accessibilityRole="alert">
            <AppText variant="xs" style={{ color: colours.errorFg }}>
              {actionError}
            </AppText>
          </View>
        ) : null}
      </View>

      <BlogReadingView post={post.data} />

      <ConfirmSheet
        visible={confirming}
        title={BLOGS_COPY.deleteTitle}
        body={BLOGS_COPY.deleteBody}
        confirmLabel={BLOGS_COPY.delete}
        cancelLabel={BLOGS_COPY.cancel}
        pending={unpublish.isPending}
        onConfirm={confirmDelete}
        onClose={() => setConfirming(false)}
        testID="blog-delete-sheet"
      />
    </View>
  );
}

function ToolButton({
  icon,
  label,
  onPress,
  filled = false,
  destructive = false,
  loading = false,
  testID,
}: {
  icon: IconName;
  label: string;
  onPress: () => void;
  filled?: boolean;
  destructive?: boolean;
  loading?: boolean;
  testID?: string;
}) {
  const { colours, radius } = useTheme();
  const fg = destructive ? colours.destructive : colours.textPrimary;
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled: loading, busy: loading }}
      disabled={loading}
      onPress={onPress}
      style={({ pressed }) => [
        styles.tool,
        { borderRadius: radius.default, backgroundColor: filled || pressed ? colours.surface2 : "transparent" },
      ]}
    >
      {loading ? <ActivityIndicator size="small" color={fg} /> : <Icon name={icon} size={14} colour={fg} />}
      <AppText variant="xs" weight={500} style={{ color: fg }}>
        {label}
      </AppText>
    </Pressable>
  );
}

/** The snapshot — web PublicAnswerView (question mode) / BlogArticleView
 *  (title mode), phone layout. */
function BlogReadingView({ post }: { post: BlogPostPublic }) {
  const { colours, radius } = useTheme();
  const insets = useSafeAreaInsets();
  const reading = useMemo(() => blogReading(post), [post]);
  const blocks = useMemo(() => chunkMarkdown(reading.body), [reading.body]);
  const references = useMemo(() => [...reading.references].sort((a, b) => a.n - b.n), [reading.references]);
  const [copied, copy] = useCopiedFlash();
  const date = reading.showByline ? formatDate(post.created_at) : "";

  const copyChip = (
    <Pressable
      testID="blog-copy-content"
      accessibilityRole="button"
      accessibilityLabel={copied ? BLOGS_COPY.copied : reading.copyLabel}
      onPress={() => void copy(reading.copyText)}
      style={({ pressed }) => [styles.copyChip, { borderRadius: radius.default, backgroundColor: pressed ? colours.surface3 : colours.surface2 }]}
    >
      <Icon name={copied ? "check" : "copy"} size={12} colour={colours.textPrimary} />
      <AppText variant="xs" weight={500}>
        {copied ? BLOGS_COPY.copied : reading.copyLabel}
      </AppText>
    </Pressable>
  );

  return (
    <ScrollView contentContainerStyle={[styles.reading, { paddingBottom: 32 + insets.bottom }]} testID="blog-reading">
      {reading.question !== null ? (
        <View style={[styles.questionCard, { backgroundColor: colours.surface1, borderColor: colours.border, borderRadius: radius.xl }]}>
          <View style={styles.questionHead}>
            <AppText variant="xs" weight={600} tone="muted">
              {BLOGS_COPY.question}
            </AppText>
            {reading.subtypeLabel ? <Pill label={reading.subtypeLabel} tone="primary" /> : null}
          </View>
          <AppText variant="base" weight={500} selectable>
            {reading.question}
          </AppText>
        </View>
      ) : null}

      {reading.heading !== null || (reading.hero && reading.subtypeLabel) ? (
        <View style={[styles.hero, reading.question !== null && styles.heroAfterQuestion]}>
          {reading.hero && reading.subtypeLabel ? <Pill label={reading.subtypeLabel} tone="primary" /> : null}
          {reading.heading !== null ? (
            <AppText variant="h2" weight={700} align="center" accessibilityRole="header" selectable>
              {reading.heading}
            </AppText>
          ) : null}
          {reading.showByline ? (
            <AppText variant="sm" tone="muted" align="center">
              {blogByline(date)}
            </AppText>
          ) : null}
        </View>
      ) : null}

      <View style={styles.copyRow}>{copyChip}</View>
      {reading.mode === "title" ? <View style={[styles.divider, { backgroundColor: colours.border }]} /> : null}

      {blocks.map((text, i) => (
        <View key={i} style={styles.block}>
          <Markdown content={text} variant="reader" />
        </View>
      ))}

      {references.length > 0 ? (
        <View style={[styles.refs, { borderTopColor: colours.border }]}>
          <AppText variant="sm" weight={600} accessibilityRole="header" style={styles.refsHeading}>
            {`${BLOGS_COPY.references} (${references.length})`}
          </AppText>
          {references.map((ref) => (
            <View key={`${ref.n}-${ref.ref_id}`} style={styles.block}>
              <ReferenceCard reference={ref} />
            </View>
          ))}
        </View>
      ) : null}

      <AgentOutputDisclaimer />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
  centre: { flex: 1, alignItems: "center", justifyContent: "center", gap: 12, padding: 32 },
  toolbar: { paddingHorizontal: 12, paddingVertical: 8, borderBottomWidth: StyleSheet.hairlineWidth, gap: 8 },
  toolbarRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 8 },
  toolbarEnd: { marginStart: "auto" },
  tool: { flexDirection: "row", alignItems: "center", gap: 6, minHeight: 36, paddingHorizontal: 10 },
  actionError: { borderRadius: 6, padding: 8 },
  reading: { paddingHorizontal: 16, paddingTop: 24 },
  questionCard: { borderWidth: 1, padding: 16, gap: 8 },
  questionHead: { flexDirection: "row", alignItems: "center", gap: 8 },
  hero: { alignItems: "center", gap: 12 },
  heroAfterQuestion: { marginTop: 24 },
  copyRow: { flexDirection: "row", justifyContent: "center", marginTop: 16, marginBottom: 16 },
  copyChip: { flexDirection: "row", alignItems: "center", gap: 6, minHeight: 32, paddingHorizontal: 10 },
  divider: { height: StyleSheet.hairlineWidth, marginBottom: 24 },
  block: { paddingBottom: 12 },
  refs: { borderTopWidth: StyleSheet.hairlineWidth, paddingTop: 16, marginTop: 12 },
  refsHeading: { marginBottom: 12 },
});
