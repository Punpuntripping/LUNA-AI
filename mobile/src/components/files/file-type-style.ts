import {
  coerceFileDocType,
  fileTypeFamily,
  sectionOwnerSide,
  type FileDocType,
  type FileTypeFamily,
  type SectionOwnerSide,
} from "@contracts";

import type { IconName } from "@/components/Icon";
import { withAlpha } from "@/theme/alpha";
import type { ColourName, Colours } from "@/theme/tokens.generated";

// The «الملفات» identity — port of web components/files/file-type-style.tsx:
// one icon per document type, one tint per FAMILY (five families, never a
// colour per type), on the existing theme tokens only, so light and dark both
// follow the palette. No React Native here so `npm test` covers it.

/**
 * Web `FILE_TYPE_ICONS` (lucide) on the app's glyphs — same name where the
 * app has it (Icon.tsx keeps the lucide names: Gavel → `gavel`, …); FilePenLine
 * → `draft`, MessageCircle → `chat`, PenLine → `edit`, BookOpen → `open`,
 * FileText → `document`.
 */
export const FILE_TYPE_ICONS: Record<FileDocType, IconName> = {
  judgment: "gavel",
  hearing_minutes: "clipboardList",
  claim: "draft",
  memo: "scrollText",
  contract: "handshake",
  chat: "chat",
  letter: "mail",
  financial: "receipt",
  official_record: "stamp",
  expert_report: "microscope",
  statement: "edit",
  user_notes: "stickyNote",
  reference: "open",
  other: "document",
};

/** A theme colour, optionally at an opacity (the web's Tailwind `/n`). */
export interface Tint {
  colour: ColourName;
  alpha?: number;
}

/** The tint in the current scheme's colours. */
export function tintColour(colours: Colours, tint: Tint): string {
  const value = colours[tint.colour];
  return tint.alpha === undefined ? value : withAlpha(value, tint.alpha);
}

export interface FamilyStyle {
  /** The icon tile: background, glyph, and an outline for «general». */
  tileBg: Tint;
  tileFg: Tint;
  tileBorder: Tint | null;
  /** The slim spine on the card's start edge. */
  spine: Tint;
  /** The type label beside the tile. */
  label: Tint;
}

/**
 * | family         | types                                            | tokens                |
 * | -------------- | ------------------------------------------------ | --------------------- |
 * | court          | حكم · محضر جلسة · صحيفة دعوى · مذكرة · تقرير خبرة | primary (sage)        |
 * | records        | عقد · سجل رسمي · إقرار                            | info (slate blue)     |
 * | money          | مستند مالي                                       | warning (amber)       |
 * | correspondence | مراسلة · خطاب                                     | muted / text-muted    |
 * | general        | ملاحظاتي · مرجع · أخرى · بلا نوع                   | plain paper (outline) |
 *
 * Web Tailwind → app tokens: muted = surface2, card = surface1,
 * muted-foreground = text-muted = textMuted.
 */
export const FILE_FAMILY_STYLES: Record<FileTypeFamily, FamilyStyle> = {
  court: {
    tileBg: { colour: "primary", alpha: 0.1 },
    tileFg: { colour: "primary" },
    tileBorder: null,
    spine: { colour: "primary", alpha: 0.7 },
    label: { colour: "primary" },
  },
  records: {
    tileBg: { colour: "infoBg" },
    tileFg: { colour: "infoFg" },
    tileBorder: null,
    spine: { colour: "infoFg", alpha: 0.5 },
    label: { colour: "infoFg" },
  },
  money: {
    tileBg: { colour: "warningBg" },
    tileFg: { colour: "warningFg" },
    tileBorder: null,
    spine: { colour: "warningFg", alpha: 0.5 },
    label: { colour: "warningFg" },
  },
  correspondence: {
    tileBg: { colour: "surface2" },
    tileFg: { colour: "textMuted" },
    tileBorder: null,
    spine: { colour: "textMuted", alpha: 0.4 },
    label: { colour: "textMuted" },
  },
  general: {
    tileBg: { colour: "surface1" },
    tileFg: { colour: "textMuted" },
    tileBorder: { colour: "border" },
    spine: { colour: "borderStrong" },
    label: { colour: "textMuted" },
  },
};

export function fileTypeIcon(docType: unknown): IconName {
  return FILE_TYPE_ICONS[coerceFileDocType(docType) ?? "other"];
}

export function fileFamilyStyle(docType: unknown): FamilyStyle {
  return FILE_FAMILY_STYLES[fileTypeFamily(docType)];
}

/** The owner tag's tint (web FileSections `OWNER_SIDE_TAG`): the claimant's
 *  side, the respondent's side, whoever decides or issues, an outline for
 *  everyone else. */
export const OWNER_SIDE_TAG: Record<SectionOwnerSide, { bg: Tint; fg: Tint; border: Tint | null }> = {
  claimant: { bg: { colour: "primary", alpha: 0.1 }, fg: { colour: "primary" }, border: null },
  respondent: { bg: { colour: "infoBg" }, fg: { colour: "infoFg" }, border: null },
  official: { bg: { colour: "surface2" }, fg: { colour: "textMuted" }, border: null },
  other: { bg: { colour: "surface1" }, fg: { colour: "textMuted" }, border: { colour: "border" } },
};

export function ownerTagStyle(ownerClass: string | null | undefined) {
  return OWNER_SIDE_TAG[sectionOwnerSide(ownerClass)];
}
