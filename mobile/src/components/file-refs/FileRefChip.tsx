import { memo } from "react";
import { StyleSheet, Text, View, type StyleProp, type ViewStyle } from "react-native";

import { FILE_REFS_AR, type FileRefRow } from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { LRI, PDI } from "@/components/markdown/links";
import { fontFamilyFor } from "@/theme/fonts";
import { useTheme } from "@/theme/ThemeProvider";
import { typeVariants } from "@/theme/typography";

import { FILE_REF_SQUARE_CHROME, isWholeDocument } from "./file-refs-model";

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
  minHeight = typeVariants.xs.lineHeight + FILE_REF_SQUARE_CHROME,
  style,
}: {
  row: Pick<FileRefRow, "section_seq">;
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
          backgroundColor: colours.fileRefBg,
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
          style={{ color: colours.fileRefFg }}
        >
          {`${row.section_seq}`}
        </AppText>
      )}
    </View>
  );
}

/**
 * The chip in the report body: a NESTED Text span (like the `[n]`
 * CitationPill), not an inline view — tap → the section's sheet. Its
 * accessible name says which document («القسم 7 من الحكم المرفق»), as the
 * web's aria-label.
 *
 * Both platforms mis-place inline views inside right-to-left paragraphs: the
 * paragraph keeps the gap at the right spot but draws the square elsewhere,
 * over other words (iPhone, owner screenshot 2026-12-03, WI-7; Android
 * build 4, owner screenshot 2026-12-13). A span flows with the text, so it
 * can't drift; it loses only the rounded corners and shadow. A whole-document
 * ref (`[F2]`) reads «الملف».
 */
export const FileRefChip = memo(function FileRefChip({
  row,
  onOpen,
}: {
  row: FileRefRow;
  onOpen: (ref: string) => void;
}) {
  const { colours } = useTheme();
  const label = isWholeDocument(row) ? "الملف" : `${row.section_seq}`;
  return (
    <Text
      testID={`file-ref-chip-${row.ref_id}`}
      accessibilityRole="link"
      accessibilityLabel={FILE_REFS_AR.chipLabel(row)}
      onPress={() => onOpen(row.ref_id)}
      suppressHighlighting={false}
      style={{
        fontFamily: fontFamilyFor[600],
        fontSize: 13,
        color: colours.fileRefFg,
        backgroundColor: colours.fileRefBg,
      }}
    >
      {`${LRI} ${label} ${PDI}`}
    </Text>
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
});
