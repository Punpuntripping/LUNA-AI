import type { WiLinks } from "@/lib/markdown/wi-aliases";

import type { RenderFileRef } from "./file-ref-render";

export type MarkdownVariant = "chat" | "reader";

export interface MarkdownAdapterProps {
  /** Already preprocessed (images stripped, citations linkified). */
  content: string;
  streaming?: boolean;
  /** A single newline inside a paragraph renders as a line break (web
   *  `white-space: pre-line`). «رسائل ريحان» bodies only — never chat.
   *  Engine B only; the A spike (dev-markdown screen) ignores it. */
  breaks?: boolean;
  onCitationPress?: (n: number) => void;
  /** Per number: does `[n]` take `onCitationPress`? Omitted = every one does.
   *  A `false` renders the muted, inert marker (web CitationMarker with no
   *  `onClick` — e.g. a prior-report reply's number with no quote behind it).
   *  Keep it identity-stable: the markdown re-renders when it changes. */
  isCitationPressable?: (n: number) => boolean;
  /** Accessible name of `[n]` (default «فتح المرجع رقم n», web CitationMarker;
   *  a quote marker says «عرض المرجع رقم n», web QuoteRefMarker).
   *  Identity-stable, like the above. */
  citationLabel?: (n: number) => string;
  /** «من مستنداتك» tags (`fileref:` links, `linkifyFileRefs`) → this; without
   *  it a `fileref:` link is its plain text. Engine B only. */
  renderFileRef?: RenderFileRef;
  /** Card aliases in the text («WI-3», web `remarkWiLinks` + MarkdownRenderer
   *  `wiLinks`): each one `resolve` finds a card for becomes a link that
   *  `open`s it; the rest stay text. Code and the text of links are never
   *  touched. The report viewer only. Identity-stable. Engine B only. */
  wiLinks?: WiLinks;
  /** Per `[n]`: the `wi_seq` of the earlier report a carried source came from
   *  (web `carriedOriginByN`, D23) — the marker shows «WI-seq» and still opens
   *  source n; `null` = the plain «[n]». Identity-stable. Engine B only. */
  citationWiSeq?: (n: number) => number | null;
  variant: MarkdownVariant;
}
