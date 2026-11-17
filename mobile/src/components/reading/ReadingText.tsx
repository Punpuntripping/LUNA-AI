import { createContext, useContext, useMemo, type ReactNode } from "react";

import { LINE_SPACING, SIZE_STEPS, useReadingPrefs } from "@/stores/reading-prefs";

/** What «إعدادات الخط» asks of the text inside a reading surface. */
export interface ReadingTextStyle {
  /** Multiplies the variant's font size. */
  scale: number;
  /** Multiplies the variant's leading (on top of `scale`). */
  leading: number;
  justify: boolean;
}

const ReadingTextContext = createContext<ReadingTextStyle | null>(null);

/** Read by AppText: `null` outside a reading surface (app chrome is never resized). */
export function useReadingTextStyle(): ReadingTextStyle | null {
  return useContext(ReadingTextContext);
}

/** Wraps a reading surface (rendered markdown): every AppText inside follows
 *  the reader's «إعدادات الخط». */
export function ReadingText({ children }: { children: ReactNode }) {
  const sizeStep = useReadingPrefs((s) => s.sizeStep);
  const spacing = useReadingPrefs((s) => s.spacing);
  const justify = useReadingPrefs((s) => s.justify);
  const value = useMemo<ReadingTextStyle>(
    () => ({ scale: SIZE_STEPS[sizeStep] ?? 1, leading: LINE_SPACING[spacing], justify }),
    [sizeStep, spacing, justify],
  );
  return <ReadingTextContext.Provider value={value}>{children}</ReadingTextContext.Provider>;
}
