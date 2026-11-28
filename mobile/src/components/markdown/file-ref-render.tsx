import { createContext, useContext, type ReactNode } from "react";

/**
 * Draws one «من مستنداتك» tag of a report body for its canonical ref
 * (`"F3.S7"` / `"F3"`) — the web MarkdownRenderer's `renderFileRef`. `null`
 * hides the tag (a ref with no row yet, or one the publisher did not resolve).
 * Keep it identity-stable: the markdown re-renders when it changes.
 */
export type RenderFileRef = (ref: string) => ReactNode;

const FileRefRenderContext = createContext<RenderFileRef | null>(null);

/**
 * Every `Markdown` inside renders file-ref tags through `renderFileRef` — for
 * a host that draws one report body in many markdown chunks (ArtifactBody's
 * list). `null` (or no provider) → the tags stay the text they were written
 * as, like the web without `renderFileRef`. A `Markdown` `renderFileRef` prop
 * wins over this.
 */
export function FileRefRenderProvider({
  renderFileRef,
  children,
}: {
  renderFileRef: RenderFileRef | null;
  children: ReactNode;
}) {
  return <FileRefRenderContext.Provider value={renderFileRef}>{children}</FileRefRenderContext.Provider>;
}

/** The nearest provider's renderer; `null` outside one. */
export function useFileRefRenderer(): RenderFileRef | null {
  return useContext(FileRefRenderContext);
}
