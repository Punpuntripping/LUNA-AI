import type { AngleClientConfidence, AngleGapKind, AngleKind, AngleSectionSide } from "@contracts";

import { withAlpha } from "@/theme/alpha";
import type { Colours } from "@/theme/tokens.generated";

// The angle map's tints — port of the web's components/files/angles/angle-style.ts.
// The theme's existing status families only, so light and dark come for free:
// يقوّي = success, يطعن = error, يجب الرد = warning. Tailwind → tokens:
// `bg-success` = successBg, `text-success-fg` = successFg, `/50` = withAlpha(…, 0.5).

export interface AngleKindColours {
  /** `solid` — the angle's number: a filled circle (bg = fg token, text = bg token). */
  solidBg: string;
  solidFg: string;
  /** `soft` — the kind pill on a card. */
  softBg: string;
  softFg: string;
  /** `text` — the kind's text colour; also `edge` (a card's start border) and `line` (the map's line). */
  fg: string;
  /** `ring` — the card picked on the map (`ring-*-fg/60`). */
  ring: string;
  /** `chip` — a section number's border on the map (`border-*-fg/50`). */
  chipBorder: string;
}

function family(bg: string, fg: string): AngleKindColours {
  return {
    solidBg: fg,
    solidFg: bg,
    softBg: bg,
    softFg: fg,
    fg,
    ring: withAlpha(fg, 0.6),
    chipBorder: withAlpha(fg, 0.5),
  };
}

export function angleKindColours(colours: Colours, kind: AngleKind): AngleKindColours {
  switch (kind) {
    case "attack":
      return family(colours.errorBg, colours.errorFg);
    case "answer":
      return family(colours.warningBg, colours.warningFg);
    default:
      return family(colours.successBg, colours.successFg);
  }
}

/** الموكّل / الخصم / محايد — the same families as the section owner tags. */
export function angleSideColours(colours: Colours, side: AngleSectionSide): { bg: string; fg: string } {
  switch (side) {
    case "own":
      return { bg: withAlpha(colours.primary, 0.1), fg: colours.primary };
    case "opp":
      return { bg: colours.errorBg, fg: colours.errorFg };
    default:
      return { bg: colours.surface2, fg: colours.textMuted };
  }
}

/** A gap's kind label colour. */
export function angleGapColour(colours: Colours, kind: AngleGapKind): string {
  switch (kind) {
    case "contradiction":
      return colours.errorFg;
    case "unanswered":
      return colours.warningFg;
    default:
      return colours.infoFg;
  }
}

/** The client's confidence pill (`border-*-fg/50 text-*-fg`). */
export function angleConfidenceColours(colours: Colours, confidence: AngleClientConfidence): { border: string; fg: string } {
  const fg = confidence === "clear" ? colours.successFg : confidence === "likely" ? colours.warningFg : colours.errorFg;
  return { border: withAlpha(fg, 0.5), fg };
}
