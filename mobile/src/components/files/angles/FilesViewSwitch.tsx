import { Pressable, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import { AppText } from "@/components/AppText";
import { ANGLES_COPY } from "@/files/copy";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import type { FilesView } from "./angles-model";

export type { FilesView } from "./angles-model";
export { DEFAULT_FILES_VIEW } from "./angles-model";

export interface FilesViewSwitchProps {
  value: FilesView;
  onChange: (view: FilesView) => void;
  style?: StyleProp<ViewStyle>;
}

const OPTIONS: { view: FilesView; label: string }[] = [
  { view: "angles", label: ANGLES_COPY.viewAngles },
  { view: "files", label: ANGLES_COPY.viewFiles },
];

/**
 * «الخيوط» | «الملفات» — «الخيوط» first, «الملفات» open by default (the host
 * keeps the value; start it at `DEFAULT_FILES_VIEW`). Port of the web's
 * `FilesViewSwitch` (components/files/angles/AnglesViews.tsx): a segmented
 * pill, the chosen option raised on the page background.
 */
export function FilesViewSwitch({ value, onChange, style }: FilesViewSwitchProps) {
  const { colours, radius, shadows } = useTheme();
  return (
    <View
      accessibilityRole="tablist"
      accessibilityLabel={ANGLES_COPY.viewSwitchLabel}
      style={[
        styles.root,
        { borderColor: colours.border, backgroundColor: withAlpha(colours.surface2, 0.4), borderRadius: radius.default },
        style,
      ]}
    >
      {OPTIONS.map((o) => {
        const active = value === o.view;
        return (
          <Pressable
            key={o.view}
            accessibilityRole="tab"
            accessibilityState={{ selected: active }}
            accessibilityLabel={o.label}
            onPress={() => onChange(o.view)}
            // 44 pt touch target around a 30 pt pill (the web's max-md:py-1.5).
            hitSlop={{ top: 7, bottom: 7 }}
            style={({ pressed }) => [
              styles.option,
              { borderRadius: radius.md },
              active && { backgroundColor: colours.canvas, boxShadow: shadows.shadowSm },
              pressed && !active && { opacity: 0.6 },
            ]}
            testID={`files-view-${o.view}`}
          >
            <AppText variant="xs" weight={500} tone={active ? "primary" : "muted"} align="center">
              {o.label}
            </AppText>
          </Pressable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flexDirection: "row", alignSelf: "flex-start", borderWidth: 1, padding: 2, direction: "rtl" },
  option: { minWidth: 80, paddingHorizontal: 12, paddingVertical: 6, alignItems: "center", justifyContent: "center" },
});
