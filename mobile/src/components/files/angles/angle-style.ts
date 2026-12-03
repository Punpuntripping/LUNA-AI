import type { AngleClientConfidence, AngleGapKind, AngleKind, AngleSectionSide } from "@contracts";

import { withAlpha } from "@/theme/alpha";
import { threadColours, type ThreadFamily } from "@/theme/thread";
import type { Colours } from "@/theme/tokens.generated";

// The angle map's tints — port of the web's components/files/angles/angle-style.ts.
// TWO colours only (owner 2026-11-28, `--thread-*`, light + dark): mauve = what is
// FOR the client, sky = what is AGAINST them. يقوّي = mauve, يطعن = soft mauve
// (an attack on the opponent is still a point for the client), يجب الرد = sky.
// Everything that is neither (OCR doubt, confidence) stays neutral grey.
// Tailwind → tokens: see src/theme/thread.ts; `/60` = withAlpha(…, 0.6).

export interface AngleKindColours {
  /** `solid` — the angle's number: a filled circle. */
  solidBg: string;
  solidFg: string;
  /** `soft` — the kind pill on a card. */
  softBg: string;
  softFg: string;
  /** `text` — the kind's label colour (also a map chip's number). */
  text: string;
  /** `edge` / `line` — a card's start border, the map's line along a row, the legend line. */
  line: string;
  /** `ring` — the card picked on the map. */
  ring: string;
  /** `chip` — a section number's border on the map. */
  chipBorder: string;
}

/** Per kind: the family, and the ring / chip-border opacities the web gives it. */
const KIND_FAMILY: Record<AngleKind, { family: ThreadFamily; ring: number; chip: number }> = {
  strengthen: { family: "mauve", ring: 0.6, chip: 0.45 },
  attack: { family: "mauve-soft", ring: 0.7, chip: 0.6 },
  answer: { family: "sky", ring: 0.6, chip: 0.45 },
};

export function angleKindFamily(kind: AngleKind): ThreadFamily {
  return (KIND_FAMILY[kind] ?? KIND_FAMILY.strengthen).family;
}

export function angleKindColours(colours: Colours, kind: AngleKind): AngleKindColours {
  const spec = KIND_FAMILY[kind] ?? KIND_FAMILY.strengthen;
  const t = threadColours(colours, spec.family);
  return {
    solidBg: t.solid,
    solidFg: t.solidFg,
    softBg: t.tint,
    softFg: t.ink,
    text: t.ink,
    line: t.line,
    ring: withAlpha(t.line, spec.ring),
    chipBorder: withAlpha(t.line, spec.chip),
  };
}

/** الموكّل / الخصم / محايد — the section owner tags. */
export function angleSideColours(colours: Colours, side: AngleSectionSide): { bg: string; fg: string } {
  switch (side) {
    case "own": {
      const t = threadColours(colours, "mauve");
      return { bg: t.tint, fg: t.ink };
    }
    case "opp": {
      const t = threadColours(colours, "sky");
      return { bg: t.tint, fg: t.ink };
    }
    default:
      return { bg: colours.surface2, fg: colours.textMuted };
  }
}

/** Every gap is a weak spot in the client's file: تعارض / ناقص / بلا رد — sky. */
export function angleGapColour(colours: Colours, _kind: AngleGapKind): string {
  return threadColours(colours, "sky").ink;
}

/** How sure the mapper is of the client: واضح = mauve, the rest neutral. */
export function angleConfidenceColours(colours: Colours, confidence: AngleClientConfidence): { border: string; fg: string } {
  if (confidence === "clear") {
    const t = threadColours(colours, "mauve");
    return { border: withAlpha(t.line, 0.5), fg: t.ink };
  }
  return { border: colours.borderStrong, fg: colours.textSecondary };
}

/** «قد يكون خطأ قراءة» — neither for nor against: neutral (web `bg-muted text-text-secondary`). */
export function angleOcrSuspectColours(colours: Colours): { bg: string; fg: string } {
  return { bg: colours.surface2, fg: colours.textSecondary };
}
