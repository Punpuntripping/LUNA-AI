import type { AngleClientConfidence, AngleGapKind, AngleKind, AngleSectionSide } from "@/lib/contracts";

/**
 * The angle map's tints — TWO colours only (owner 2026-11-28, globals.css
 * `--thread-*`, light + dark): mauve (the brand aubergine, the user's own
 * colour) = what is FOR the client, sky = what is AGAINST them. يقوّي =
 * mauve, يطعن = soft mauve (an attack on the opponent is still a point for the
 * client), يجب الرد = sky.
 * Everything that is neither (OCR doubt, confidence) stays neutral grey.
 * `line` is the map's line along an angle's row and the card's edge, `chip`
 * its section numbers.
 */
export const ANGLE_KIND_STYLE: Record<
  AngleKind,
  { solid: string; soft: string; text: string; edge: string; ring: string; line: string; chip: string }
> = {
  strengthen: {
    solid: "bg-thread-mauve-solid text-thread-mauve-solid-fg",
    soft: "bg-thread-mauve text-thread-mauve-ink",
    text: "text-thread-mauve-ink",
    edge: "border-s-thread-mauve-line",
    ring: "ring-thread-mauve-line/60",
    line: "bg-thread-mauve-line",
    chip: "border-thread-mauve-line/45 text-thread-mauve-ink",
  },
  attack: {
    solid: "bg-thread-mauve-soft-solid text-thread-mauve-soft-solid-fg",
    soft: "bg-thread-mauve-soft text-thread-mauve-soft-ink",
    text: "text-thread-mauve-soft-ink",
    edge: "border-s-thread-mauve-soft-line",
    ring: "ring-thread-mauve-soft-line/70",
    line: "bg-thread-mauve-soft-line",
    chip: "border-thread-mauve-soft-line/60 text-thread-mauve-soft-ink",
  },
  answer: {
    solid: "bg-thread-sky-solid text-thread-sky-solid-fg",
    soft: "bg-thread-sky text-thread-sky-ink",
    text: "text-thread-sky-ink",
    edge: "border-s-thread-sky-line",
    ring: "ring-thread-sky-line/60",
    line: "bg-thread-sky-line",
    chip: "border-thread-sky-line/45 text-thread-sky-ink",
  },
};

/** الموكّل / الخصم / محايد — the section owner tags. */
export const ANGLE_SIDE_TAG: Record<AngleSectionSide, string> = {
  own: "bg-thread-mauve text-thread-mauve-ink",
  opp: "bg-thread-sky text-thread-sky-ink",
  neutral: "bg-muted text-text-muted",
};

/** Every gap is a weak spot in the client's file: تعارض / ناقص / بلا رد — sky. */
export const ANGLE_GAP_STYLE: Record<AngleGapKind, string> = {
  contradiction: "text-thread-sky-ink",
  missing: "text-thread-sky-ink",
  unanswered: "text-thread-sky-ink",
};

/** How sure the mapper is of the client: واضح = mauve, the rest neutral. */
export const ANGLE_CONFIDENCE_STYLE: Record<AngleClientConfidence, string> = {
  clear: "border-thread-mauve-line/50 text-thread-mauve-ink",
  likely: "border-border-strong text-text-secondary",
  unclear: "border-border-strong text-text-secondary",
};

/** «قد يكون خطأ قراءة» — neither for nor against: neutral. */
export const ANGLE_OCR_SUSPECT = "bg-muted text-text-secondary";
