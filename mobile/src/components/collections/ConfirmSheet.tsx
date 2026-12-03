import { ActivityIndicator, Pressable, StyleSheet, View } from "react-native";

import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { useTheme } from "@/theme/ThemeProvider";

export interface ConfirmSheetProps {
  visible: boolean;
  title: string;
  body: string;
  confirmLabel: string;
  cancelLabel: string;
  /** The request runs: the sheet stays, the confirm row spins, nothing closes it. */
  pending?: boolean;
  /** Arabic failure line (stays in the sheet). */
  error?: string | null;
  onConfirm: () => void;
  onClose: () => void;
  testID?: string;
}

/** A destructive confirm (web AlertDialog: title, consequence, «حذف» / «إلغاء»)
 *  as a bottom sheet — the DeleteFromLibrarySheet look. */
export function ConfirmSheet({ visible, title, body, confirmLabel, cancelLabel, pending = false, error, onConfirm, onClose, testID }: ConfirmSheetProps) {
  const { colours } = useTheme();
  const dismiss = () => {
    if (!pending) onClose();
  };
  return (
    <Sheet visible={visible} onClose={dismiss} testID={testID}>
      <AppText variant="base" weight={600} style={styles.title} accessibilityRole="header">
        {title}
      </AppText>
      <AppText variant="sm" tone="secondary" style={styles.line}>
        {body}
      </AppText>
      {error ? (
        <AppText variant="sm" tone="destructive" style={styles.line} accessibilityLiveRegion="polite">
          {error}
        </AppText>
      ) : null}
      <Pressable
        testID={testID ? `${testID}-confirm` : undefined}
        accessibilityRole="button"
        accessibilityLabel={confirmLabel}
        accessibilityState={{ disabled: pending, busy: pending }}
        disabled={pending}
        onPress={onConfirm}
        style={({ pressed }) => [styles.row, pressed && { backgroundColor: colours.surface2 }]}
      >
        {pending ? <ActivityIndicator size="small" color={colours.destructive} /> : <Icon name="trash" size={20} colour={colours.destructive} />}
        <AppText variant="base" style={[styles.label, { color: colours.destructive }]}>
          {confirmLabel}
        </AppText>
      </Pressable>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={cancelLabel}
        accessibilityState={{ disabled: pending }}
        disabled={pending}
        onPress={dismiss}
        style={({ pressed }) => [styles.row, styles.cancel, pressed && { backgroundColor: colours.surface2 }]}
      >
        <View style={styles.flex}>
          <AppText variant="base" weight={600} tone="muted" align="center">
            {cancelLabel}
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
