import { useState } from "react";
import { Pressable, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import { ActionSheet, type SheetAction } from "@/components/ActionSheet";
import { Icon } from "@/components/Icon";
import { FILES_COPY } from "@/files/copy";
import { modalCoordinator } from "@/lib/modal-coordinator";
import { useTheme } from "@/theme/ThemeProvider";

/**
 * The «⋮» of a file card — web `FileCardMenu`: «فتح» and «حذف من الملفات»
 * (the Phase-3 «أضف إلى محادثة» is not live on the web either, so it is not
 * here). A sibling of the card's press target, never inside it.
 */
export function FileCardMenu({
  onOpen,
  onRequestDelete,
  style,
  testID,
}: {
  onOpen: () => void;
  onRequestDelete: () => void;
  style?: StyleProp<ViewStyle>;
  testID?: string;
}) {
  const { colours } = useTheme();
  const [open, setOpen] = useState(false);
  // The sheet closes first; the next screen / the confirm sheet waits until its
  // dismissal has finished (iOS refuses a modal while another is dismissing).
  const actions: SheetAction[] = [
    { key: "open", label: FILES_COPY.open, icon: "files", onPress: () => modalCoordinator.whenSettled(onOpen) },
    {
      key: "remove",
      label: FILES_COPY.removeFromLibrary,
      icon: "trash",
      destructive: true,
      onPress: () => modalCoordinator.whenSettled(onRequestDelete),
    },
  ];
  return (
    <View style={style}>
      <Pressable
        testID={testID}
        accessibilityRole="button"
        accessibilityLabel={FILES_COPY.cardMenu}
        hitSlop={4}
        onPress={() => setOpen(true)}
        style={({ pressed }) => [styles.button, { opacity: pressed ? 0.6 : 1 }]}
      >
        <Icon name="more" size={18} colour={colours.textMuted} />
      </Pressable>
      <ActionSheet
        visible={open}
        onClose={() => setOpen(false)}
        actions={actions}
        testID={testID ? `${testID}-sheet` : undefined}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  // Web `max-md:h-9 max-md:w-9`; the slop lifts the target to 44.
  button: { width: 36, height: 36, alignItems: "center", justifyContent: "center" },
});
