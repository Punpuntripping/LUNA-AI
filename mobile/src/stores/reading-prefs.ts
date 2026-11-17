import { File, Paths } from "expo-file-system";
import { create } from "zustand";

// «إعدادات الخط» — how reading text (answers, outputs, sources) is set: size,
// line spacing, justification. Per device, not a secret: a plain JSON file read
// synchronously at startup (same as the theme preference), so the first frame
// already has the reader's size.

/** Multipliers on the theme's type sizes; index `DEFAULT_SIZE_STEP` = the web's size. */
export const SIZE_STEPS = [0.85, 0.92, 1, 1.1, 1.2, 1.35, 1.5] as const;
export const DEFAULT_SIZE_STEP = 2;

export type LineSpacing = "tight" | "normal" | "wide";
/** Multipliers on the theme's leading. Naskh clips below ~0.92. */
export const LINE_SPACING: Record<LineSpacing, number> = { tight: 0.92, normal: 1, wide: 1.2 };

export interface ReadingPrefs {
  sizeStep: number;
  spacing: LineSpacing;
  justify: boolean;
}

export const DEFAULT_READING_PREFS: ReadingPrefs = { sizeStep: DEFAULT_SIZE_STEP, spacing: "normal", justify: false };

const PREFS_FILE = "rayhan.reading.json";

function readStored(): ReadingPrefs {
  try {
    const file = new File(Paths.document, PREFS_FILE);
    if (!file.exists) return DEFAULT_READING_PREFS;
    const raw: unknown = JSON.parse(file.textSync());
    if (!raw || typeof raw !== "object") return DEFAULT_READING_PREFS;
    const v = raw as Partial<Record<keyof ReadingPrefs, unknown>>;
    const sizeStep =
      typeof v.sizeStep === "number" && Number.isInteger(v.sizeStep) && v.sizeStep >= 0 && v.sizeStep < SIZE_STEPS.length
        ? v.sizeStep
        : DEFAULT_SIZE_STEP;
    const spacing = v.spacing === "tight" || v.spacing === "wide" ? v.spacing : "normal";
    return { sizeStep, spacing, justify: v.justify === true };
  } catch {
    return DEFAULT_READING_PREFS;
  }
}

function writeStored(prefs: ReadingPrefs): void {
  try {
    const file = new File(Paths.document, PREFS_FILE);
    if (!file.exists) file.create();
    file.write(JSON.stringify(prefs));
  } catch {
    // Losing the preference is harmless — it falls back to the defaults.
  }
}

interface ReadingPrefsState extends ReadingPrefs {
  update: (patch: Partial<ReadingPrefs>) => void;
  reset: () => void;
}

export const useReadingPrefs = create<ReadingPrefsState>((set, get) => ({
  ...readStored(),
  update: (patch) => {
    const { sizeStep, spacing, justify } = { ...get(), ...patch };
    const next: ReadingPrefs = {
      sizeStep: Math.max(0, Math.min(SIZE_STEPS.length - 1, sizeStep)),
      spacing,
      justify,
    };
    writeStored(next);
    set(next);
  },
  reset: () => {
    writeStored(DEFAULT_READING_PREFS);
    set(DEFAULT_READING_PREFS);
  },
}));
