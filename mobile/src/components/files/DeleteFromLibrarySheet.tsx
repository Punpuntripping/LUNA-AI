import { useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, View } from "react-native";

import type { LibraryFile } from "@contracts";

import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { FILES_COPY } from "@/files/copy";
import { useHideLibraryFile } from "@/files/use-files";
import { useTheme } from "@/theme/ThemeProvider";

/**
 * «حذف من الملفات» (plan §3.7) — web `DeleteFromLibraryDialog`: the file
 * leaves «الملفات» only and stays inside the conversations that used it. The
 * sheet stays open while the request runs and says so if it fails; the card
 * leaves the list at once (`useHideLibraryFile` is optimistic).
 */
export function DeleteFromLibrarySheet({ file, onClose }: { file: LibraryFile | null; onClose: () => void }) {
  const { colours } = useTheme();
  const hide = useHideLibraryFile();
  const [failed, setFailed] = useState(false);

  const close = () => {
    setFailed(false);
    hide.reset();
    onClose();
  };
  const dismiss = () => {
    if (!hide.isPending) close();
  };
  const confirm = () => {
    if (!file) return;
    setFailed(false);
    hide.mutate(file.item_id, { onSuccess: close, onError: () => setFailed(true) });
  };

  return (
    <Sheet visible={file !== null} onClose={dismiss} testID="files-delete-sheet">
      <AppText variant="base" weight={600} style={styles.title} accessibilityRole="header">
        {FILES_COPY.deleteTitle}
      </AppText>
      {file ? (
        <AppText variant="sm" weight={500} style={styles.line}>
          {`«${file.title}»`}
        </AppText>
      ) : null}
      <AppText variant="sm" tone="secondary" style={styles.line}>
        {FILES_COPY.deleteBody}
      </AppText>
      {failed ? (
        <AppText variant="sm" tone="destructive" style={styles.line} accessibilityLiveRegion="polite">
          {FILES_COPY.deleteError}
        </AppText>
      ) : null}
      <Pressable
        testID="files-delete-confirm"
        accessibilityRole="button"
        accessibilityLabel={FILES_COPY.deleteConfirm}
        accessibilityState={{ disabled: hide.isPending, busy: hide.isPending }}
        disabled={hide.isPending}
        onPress={confirm}
        style={({ pressed }) => [styles.row, pressed && { backgroundColor: colours.surface2 }]}
      >
        {hide.isPending ? (
          <ActivityIndicator size="small" color={colours.destructive} />
        ) : (
          <Icon name="trash" size={20} colour={colours.destructive} />
        )}
        <AppText variant="base" style={[styles.label, { color: colours.destructive }]}>
          {FILES_COPY.deleteConfirm}
        </AppText>
      </Pressable>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={FILES_COPY.cancel}
        accessibilityState={{ disabled: hide.isPending }}
        disabled={hide.isPending}
        onPress={close}
        style={({ pressed }) => [styles.row, styles.cancel, pressed && { backgroundColor: colours.surface2 }]}
      >
        <View style={styles.flex}>
          <AppText variant="base" weight={600} tone="muted" align="center">
            {FILES_COPY.cancel}
          </AppText>
        </View>
      </Pressable>
    </Sheet>
  );
}

const styles = StyleSheet.create({
  title: { paddingHorizontal: 12, paddingTop: 8, paddingBottom: 4 },
  line: { paddingHorizontal: 12, paddingBottom: 8 },
  row: { flexDirection: "row", alignItems: "center", gap: 12, minHeight: 52, paddingHorizontal: 12, borderRadius: 10 },
  label: { flex: 1, paddingVertical: 6 },
  cancel: { justifyContent: "center" },
  flex: { flex: 1 },
});
