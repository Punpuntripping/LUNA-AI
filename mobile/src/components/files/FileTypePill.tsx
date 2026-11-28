import { StyleSheet, View } from "react-native";

import { fileTypePillLabel } from "@contracts";

import { AppText } from "@/components/AppText";
import { useTheme } from "@/theme/ThemeProvider";

/**
 * The document type on a pane file card and in the pane viewer's meta line
 * («حكم», «عقد»…) — web `FileTypePill`: one quiet style for every type (the
 * pill chrome tokens), never a colour per type. Untyped / unknown / `other`
 * render nothing.
 */
export function FileTypePill({ docType }: { docType: unknown }) {
  const { colours } = useTheme();
  const label = fileTypePillLabel(docType);
  if (!label) return null;
  return (
    <View style={[styles.pill, { backgroundColor: colours.pillBg }]}>
      <AppText variant="xs" weight={500} numberOfLines={1} style={{ color: colours.pillFg }}>
        {label}
      </AppText>
    </View>
  );
}

const styles = StyleSheet.create({
  pill: { flexShrink: 0, borderRadius: 999, paddingHorizontal: 8, paddingVertical: 1 },
});
