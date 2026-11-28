import { memo } from "react";
import { PixelRatio, Pressable, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import { FILE_REFS_AR, type FileRefRow } from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { useReadingTextStyle } from "@/components/reading/ReadingText";
import { useTheme } from "@/theme/ThemeProvider";
import { MAX_FONT_SCALE, typeVariants } from "@/theme/typography";

import { fileRefChipMetrics, FILE_REF_SQUARE_CHROME, isWholeDocument } from "./file-refs-model";

/**
 * The square of a file ref (port of the web's FileRefChip.tsx): the «الخيوط»
 * section-number square showing the section number only (D1); a
 * whole-document ref (`[F2]`) shows the file icon in the same square (D8).
 * Colour (D14, owner 2026-11-28 — replaces D2's neutral): the brand's
 * aubergine/mauve pair with a soft shadow (web `--file-ref-*`, generated into
 * the theme), so the user's own file never looks like a library `[n]`. The
 * document is named in the sheet it opens.
 */

/** The same square, not interactive — the «من مستنداتك» list's lead. */
export function FileRefSquare({
  row,
  pressed = false,
  lineHeight,
  minHeight = typeVariants.xs.lineHeight + FILE_REF_SQUARE_CHROME,
  style,
}: {
  row: Pick<FileRefRow, "section_seq">;
  pressed?: boolean;
  /** The number's line height (the inline chip pins it; the list keeps the variant's). */
  lineHeight?: number;
  /** So a file-icon square is as tall as a number square. */
  minHeight?: number;
  style?: StyleProp<ViewStyle>;
}) {
  const { colours, radius, shadows } = useTheme();
  return (
    <View
      accessible={false}
      importantForAccessibility="no-hide-descendants"
      style={[
        styles.square,
        {
          borderColor: colours.fileRefBorder,
          backgroundColor: pressed ? colours.fileRefHover : colours.fileRefBg,
          boxShadow: shadows.fileRefShadow,
          borderRadius: radius.md,
          minHeight,
        },
        style,
      ]}
    >
      {isWholeDocument(row) ? (
        <Icon name="document" size={14} colour={colours.fileRefFg} />
      ) : (
        <AppText
          variant="xs"
          weight={600}
          style={[{ color: colours.fileRefFg }, lineHeight ? { lineHeight } : undefined]}
        >
          {`${row.section_seq}`}
        </AppText>
      )}
    </View>
  );
}

/**
 * The chip in the report body (an inline view inside the paragraph's Text):
 * tap → the section's sheet. Its accessible name says which document
 * («القسم 7 من الحكم المرفق»), as the web's aria-label.
 *
 * Vertical place: see `fileRefChipMetrics` (the inline view sits on the
 * baseline; `drop` centres it on the line like the web's `align-middle`).
 */
export const FileRefChip = memo(function FileRefChip({
  row,
  onOpen,
}: {
  row: FileRefRow;
  onOpen: (ref: string) => void;
}) {
  const reading = useReadingTextStyle();
  const { lineHeight, height, drop } = fileRefChipMetrics(
    reading?.scale ?? 1,
    Math.min(PixelRatio.getFontScale(), MAX_FONT_SCALE),
  );

  return (
    <Pressable
      testID={`file-ref-chip-${row.ref_id}`}
      accessibilityRole="button"
      accessibilityLabel={FILE_REFS_AR.chipLabel(row)}
      hitSlop={8}
      onPress={() => onOpen(row.ref_id)}
      // Web `mx-0.5`: inside the measured box, so the paragraph leaves room.
      style={[styles.inline, { transform: [{ translateY: drop }] }]}
    >
      {({ pressed }) => <FileRefSquare row={row} pressed={pressed} lineHeight={lineHeight} minHeight={height} />}
    </Pressable>
  );
});

const styles = StyleSheet.create({
  // Web: min-w-7 px-1.5 border rounded-md bg-card text-xs font-semibold.
  square: {
    minWidth: 26,
    paddingHorizontal: 5,
    paddingVertical: 1,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  inline: { paddingHorizontal: 2 },
});
