import { Platform } from "react-native";

import type { WiLinks } from "@/lib/markdown/wi-aliases";
import type { Colours } from "@/theme/tokens.generated";
import type { TypeVariant } from "@/theme/typography";

import type { RenderFileRef } from "../../file-ref-render";

/** Everything a block/inline renderer needs — built once per render of the
 *  root, so memoized blocks compare by identity. */
export interface RenderCtx {
  colours: Colours;
  /** Body text tier: chat = base (17/26), reader = read (17/29, roomier leading). */
  body: TypeVariant;
  selectable: boolean;
  onCitationPress?: (n: number) => void;
  /** Per number: `false` → the inert, muted marker even with `onCitationPress`. */
  isCitationPressable?: (n: number) => boolean;
  /** `[n]`'s accessible name; default «فتح المرجع رقم n» (web CitationMarker). */
  citationLabel?: (n: number) => string;
  /** «من مستنداتك»: a `fileref:` link → the host's chip (or nothing). */
  renderFileRef?: RenderFileRef;
  /** A web-checkout link (P6): the paywall when purchase entry points are
   *  visible; undefined → the link renders as plain text. */
  onCheckoutPress?: () => void;
  /** «WI-3» in the text → that card (report viewer only); unset inside a link. */
  wiLinks?: WiLinks;
  /** `[n]` of a carried source → «WI-seq» (D23); `null` = «[n]». */
  citationWiSeq?: (n: number) => number | null;
}

export const MONO = Platform.select({ ios: "Menlo", default: "monospace" });
