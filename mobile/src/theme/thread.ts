import type { Colours } from "./tokens.generated";

// «الخيوط» + «بحث شامل» — the web's `thread.*` Tailwind colours (globals.css
// `--thread-{mauve,mauve-soft,sky,sky-soft}-*`, light + dark; owner 2026-11-28).
// TWO colours only: mauve (the brand aubergine) = what serves the client, sky
// (muted «كحلي») = what is against them; each with a soft shade. Tailwind →
// here: `bg-thread-mauve` = tint, `text-thread-mauve-ink` = ink, `*-line`,
// `*-solid`, `*-solid-fg`. Anything neither for nor against stays neutral grey.

export type ThreadFamily = "mauve" | "mauve-soft" | "sky" | "sky-soft";

export const THREAD_FAMILIES: readonly ThreadFamily[] = ["mauve", "mauve-soft", "sky", "sky-soft"];

export interface ThreadColours {
  /** `bg-thread-<f>` — a tinted pill / panel. */
  tint: string;
  /** `text-thread-<f>-ink` — text on the tint, a heading in the family's colour. */
  ink: string;
  /** `*-line` — an edge, a map line, a tally segment, a chip border. */
  line: string;
  /** `bg-thread-<f>-solid` — a filled pill / number circle / icon disc. */
  solid: string;
  /** `text-thread-<f>-solid-fg` — text on `solid`. */
  solidFg: string;
}

export function threadColours(colours: Colours, family: ThreadFamily): ThreadColours {
  switch (family) {
    case "mauve-soft":
      return {
        tint: colours.threadMauveSoftTint,
        ink: colours.threadMauveSoftInk,
        line: colours.threadMauveSoftLine,
        solid: colours.threadMauveSoftSolid,
        solidFg: colours.threadMauveSoftSolidFg,
      };
    case "sky":
      return {
        tint: colours.threadSkyTint,
        ink: colours.threadSkyInk,
        line: colours.threadSkyLine,
        solid: colours.threadSkySolid,
        solidFg: colours.threadSkySolidFg,
      };
    case "sky-soft":
      return {
        tint: colours.threadSkySoftTint,
        ink: colours.threadSkySoftInk,
        line: colours.threadSkySoftLine,
        solid: colours.threadSkySoftSolid,
        solidFg: colours.threadSkySoftSolidFg,
      };
    default:
      return {
        tint: colours.threadMauveTint,
        ink: colours.threadMauveInk,
        line: colours.threadMauveLine,
        solid: colours.threadMauveSolid,
        solidFg: colours.threadMauveSolidFg,
      };
  }
}
