import { useMemo } from "react";

import { EnrichedMarkdown } from "./adapters/EnrichedMarkdown";
import { MarkedMarkdown } from "./adapters/MarkedMarkdown";
import { useFileRefRenderer, type RenderFileRef } from "./file-ref-render";
import { prepareMarkdown } from "./prepare";
import type { MarkdownAdapterProps } from "./types";

export type { MarkdownVariant } from "./types";
export { FileRefRenderProvider, type RenderFileRef } from "./file-ref-render";
export { prepareMarkdown } from "./prepare";

/** K0 spike: which renderer draws. Removed once the spike picks a winner. */
export type MarkdownEngine = "A" | "B";

export interface MarkdownProps extends Omit<MarkdownAdapterProps, "renderFileRef"> {
  /** Spike only — (A) react-native-enriched-markdown (native, needs a new dev
   *  build) or (B) marked + own renderer (pure JS, default). */
  engine?: MarkdownEngine;
  /** «من مستنداتك» (web MarkdownRenderer `renderFileRef`): each `[F3·S7]` /
   *  `[F3]` tag renders as what this returns for its canonical ref (`null`
   *  return = hidden). Omitted → the nearest `FileRefRenderProvider`; `null`
   *  → none even inside one. With no renderer the tags stay plain text and the
   *  markdown is prepared exactly as before. Engine B only. */
  renderFileRef?: RenderFileRef | null;
}

/** Assistant/reader markdown: Arabic RTL, GFM tables, `[n]` citations as
 *  pills calling `onCitationPress`, `[F3·S7]` file refs through
 *  `renderFileRef` (when a host gives one), http(s) links in the in-app browser. */
export function Markdown({ content, engine = "B", renderFileRef: own, ...rest }: MarkdownProps) {
  const inherited = useFileRefRenderer();
  const resolved = own === undefined ? inherited : own;
  const renderFileRef = engine === "B" && resolved ? resolved : undefined;
  const fileRefs = renderFileRef !== undefined;
  const prepared = useMemo(() => prepareMarkdown(content, fileRefs), [content, fileRefs]);
  return engine === "A" ? (
    <EnrichedMarkdown content={prepared} {...rest} />
  ) : (
    <MarkedMarkdown content={prepared} renderFileRef={renderFileRef} {...rest} />
  );
}
