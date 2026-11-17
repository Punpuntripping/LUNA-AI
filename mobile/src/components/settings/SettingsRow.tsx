import { Pressable, StyleSheet, View } from "react-native";

import { AppText } from "@/components/AppText";
import { Icon, type IconName } from "@/components/Icon";
import { useTheme } from "@/theme/ThemeProvider";

export interface SettingsRowProps {
  icon: IconName;
  label: string;
  /** Small count at the end of the row (e.g. unread «رسائل ريحان»). */
  badge?: string | null;
  onPress: () => void;
  testID?: string;
}

/** One «label ›» row of the settings menu (web SidebarFooter's popover rows). */
export function SettingsRow({ icon, label, badge, onPress, testID }: SettingsRowProps) {
  const { colours, radius } = useTheme();
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityValue={badge ? { text: badge } : undefined}
      onPress={onPress}
      style={({ pressed }) => [
        styles.row,
        { borderRadius: radius.xl, backgroundColor: pressed ? colours.surface3 : colours.surface2 },
      ]}
    >
      <Icon name={icon} size={20} colour={colours.textSecondary} />
      <AppText variant="base" weight={600} style={styles.label}>
        {label}
      </AppText>
      {badge ? (
        <View style={[styles.badge, { backgroundColor: colours.primary }]}>
          <AppText variant="xs" weight={700} tone="onPrimary" align="center">
            {badge}
          </AppText>
        </View>
      ) : null}
      <Icon name="chevronForward" size={14} colour={colours.textMuted} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", alignItems: "center", gap: 12, minHeight: 52, paddingHorizontal: 14 },
  label: { flex: 1 },
  badge: { minWidth: 22, paddingHorizontal: 6, borderRadius: 11 },
});
