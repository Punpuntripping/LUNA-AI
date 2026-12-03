import { router } from "expo-router";
import { useState } from "react";
import { StyleSheet, View } from "react-native";

import type { MyBlogItem } from "@contracts";

import { errorMessage } from "@/api/errors";
import { importResultLine, validateImportLink } from "@/blogs/blogs-model";
import { BLOGS_COPY } from "@/blogs/copy";
import { blogHref } from "@/blogs/hrefs";
import { useImportBlog } from "@/blogs/use-my-blogs";
import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { ErrorText, SheetHeading, SheetInput, sheetStyles } from "@/components/composer-extras/parts";
import { Icon } from "@/components/Icon";
import { useTheme } from "@/theme/ThemeProvider";

/**
 * «إضافة برابط» (web ImportBlogDialog): paste a share link (or a bare token);
 * the backend snapshot-copies the post into مدوناتي under a fresh token.
 * Idempotent — a post already held says «موجودة لديك مسبقًا» and «عرض
 * المدونة» opens the existing one. Fresh form on every open.
 */
export function ImportBlogSheet({ visible, onClose }: { visible: boolean; onClose: () => void }) {
  return (
    <Sheet visible={visible} onClose={onClose} testID="blog-import-sheet">
      {visible ? <ImportContent onClose={onClose} /> : null}
    </Sheet>
  );
}

function ImportContent({ onClose }: { onClose: () => void }) {
  const { colours } = useTheme();
  const importBlog = useImportBlog();
  const [url, setUrl] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<{ post: MyBlogItem; already: boolean } | null>(null);

  const submit = () => {
    const v = validateImportLink(url);
    if (!v.ok) {
      setError(v.error);
      return;
    }
    setError(null);
    importBlog.mutate(v.link, {
      onSuccess: (res) => setSaved({ post: res.post, already: res.already_saved }),
      onError: (err) => setError(errorMessage(err, BLOGS_COPY.importError)),
    });
  };

  const openSaved = () => {
    if (!saved) return;
    onClose();
    router.push(blogHref(saved.post.token));
  };

  return (
    <View style={sheetStyles.body}>
      <SheetHeading icon="plus" title={BLOGS_COPY.importTitle} />
      <AppText variant="sm" tone="muted">
        {BLOGS_COPY.importDescription}
      </AppText>

      {saved === null ? (
        <>
          <AppText variant="sm" weight={500} style={styles.label}>
            {BLOGS_COPY.importLabel}
          </AppText>
          <SheetInput
            ltr
            value={url}
            onChangeText={setUrl}
            autoFocus
            placeholder={BLOGS_COPY.importPlaceholder}
            accessibilityLabel={BLOGS_COPY.importLabel}
            keyboardType="url"
            autoCapitalize="none"
            autoCorrect={false}
            returnKeyType="done"
            onSubmitEditing={submit}
            editable={!importBlog.isPending}
            testID="blog-import-input"
          />
          <AppText variant="xs" tone="muted">
            {BLOGS_COPY.importHint}
          </AppText>
          {error ? <ErrorText text={error} /> : null}
          <View style={sheetStyles.buttons}>
            <Button label={BLOGS_COPY.importConfirm} onPress={submit} loading={importBlog.isPending} testID="blog-import-confirm" />
            <Button label={BLOGS_COPY.cancel} variant="ghost" onPress={onClose} disabled={importBlog.isPending} />
          </View>
        </>
      ) : (
        <>
          <View style={styles.done} accessibilityLiveRegion="polite">
            <View style={[styles.doneDot, { backgroundColor: colours.successBg }]}>
              <Icon name="check" size={14} colour={colours.successFg} />
            </View>
            <AppText variant="sm" weight={500} style={styles.flex} testID="blog-import-result">
              {importResultLine(saved.already)}
            </AppText>
          </View>
          <View style={sheetStyles.buttons}>
            <Button label={BLOGS_COPY.viewPost} variant="secondary" onPress={openSaved} testID="blog-import-open" />
            <Button label={BLOGS_COPY.close} variant="ghost" onPress={onClose} />
          </View>
        </>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  label: { marginBottom: -4 },
  done: { flexDirection: "row", alignItems: "center", gap: 8 },
  doneDot: { width: 24, height: 24, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  flex: { flex: 1 },
});
