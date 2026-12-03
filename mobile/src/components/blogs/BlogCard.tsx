import { memo } from "react";
import { StyleSheet, View } from "react-native";

import type { MyBlogItem } from "@contracts";

import { AppText } from "@/components/AppText";
import { blogCardTitle, blogKindLabel } from "@/blogs/blogs-model";
import { BLOGS_COPY } from "@/blogs/copy";
import { CardFrame, collectionStyles, Pill } from "@/components/collections/parts";
import { formatDate } from "@/lib/format";
import { useTheme } from "@/theme/ThemeProvider";

/**
 * One post of مدوناتي (web MyBlogsGrid card): «مدونة» / «سؤال», «مستوردة»
 * for an imported snapshot, the title (2 lines), the snippet (3 lines), the
 * date. The whole card opens the management view.
 */
export const BlogCard = memo(function BlogCard({ post, onOpen }: { post: MyBlogItem; onOpen: (p: MyBlogItem) => void }) {
  const { colours } = useTheme();
  const title = blogCardTitle(post.title);
  const date = formatDate(post.created_at);
  return (
    <View style={collectionStyles.cardGap}>
      <CardFrame onPress={() => onOpen(post)} accessibilityLabel={title} testID={`blog-card-${post.post_id}`}>
        <View style={collectionStyles.pills}>
          <Pill label={blogKindLabel(post.display_mode)} tone="primary" />
          {post.is_imported ? <Pill label={BLOGS_COPY.imported} tone="accent" /> : null}
        </View>
        <AppText variant="sm" weight={700} numberOfLines={2}>
          {title}
        </AppText>
        {post.snippet ? (
          <AppText variant="xs" tone="muted" numberOfLines={3} style={styles.snippet}>
            {post.snippet}
          </AppText>
        ) : null}
        {date ? (
          <AppText variant="xs" style={[styles.date, { color: colours.textSubtle }]}>
            {date}
          </AppText>
        ) : null}
      </CardFrame>
    </View>
  );
});

const styles = StyleSheet.create({
  snippet: { marginTop: 6 },
  date: { marginTop: 12 },
});
