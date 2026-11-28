import { StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import { Icon } from "@/components/Icon";
import { useTheme } from "@/theme/ThemeProvider";

import { fileFamilyStyle, fileTypeIcon, tintColour } from "./file-type-style";

const TILE_SIZES = {
  md: { box: 36, radius: 8, icon: 18 },
  lg: { box: 48, radius: 12, icon: 24 },
} as const;

/** The type's icon on its family tint — the same tile on the /files card and
 *  the file page (web `FileTypeTile`). Decorative: the label beside it is read. */
export function FileTypeTile({
  docType,
  size = "md",
  style,
}: {
  docType: unknown;
  size?: keyof typeof TILE_SIZES;
  style?: StyleProp<ViewStyle>;
}) {
  const { colours } = useTheme();
  const family = fileFamilyStyle(docType);
  const dims = TILE_SIZES[size];
  return (
    <View
      accessible={false}
      importantForAccessibility="no-hide-descendants"
      style={[
        styles.tile,
        {
          width: dims.box,
          height: dims.box,
          borderRadius: dims.radius,
          backgroundColor: tintColour(colours, family.tileBg),
          borderWidth: family.tileBorder ? StyleSheet.hairlineWidth : 0,
          borderColor: family.tileBorder ? tintColour(colours, family.tileBorder) : "transparent",
        },
        style,
      ]}
    >
      <Icon name={fileTypeIcon(docType)} size={dims.icon} colour={tintColour(colours, family.tileFg)} />
    </View>
  );
}

const styles = StyleSheet.create({
  tile: { alignItems: "center", justifyContent: "center", flexShrink: 0 },
});
