import { Fragment, type ReactElement, type ReactNode } from "react";

import { useLayoutFontScale } from "@/theme/font-scale-store";

// A live system font-size change leaves everything React mounted before it
// laid out at the old scale (theme/font-scale.ts): text, inputs, the chat
// list's cells, a report's paragraphs. The boundary remounts its children once
// the change has settled, so they lay out like a cold start. The screen loses
// its local state (scroll position, an open sheet) — the event is rare.

export function FontScaleBoundary({ children }: { children: ReactNode }) {
  const fontScale = useLayoutFontScale();
  return <Fragment key={fontScale}>{children}</Fragment>;
}

/** A Stack's `screenLayout`: each screen's content under the boundary. The
 *  navigator itself (routes, params, history) is never remounted. */
export function fontScaleScreenLayout({ children }: { children: ReactElement }): ReactElement {
  return <FontScaleBoundary>{children}</FontScaleBoundary>;
}
