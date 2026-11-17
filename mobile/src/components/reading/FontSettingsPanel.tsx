import { Pressable, StyleSheet, Switch, View } from "react-native";

import { AppText } from "@/components/AppText";
import { LinkText } from "@/components/LinkText";
import {
  DEFAULT_READING_PREFS,
  SIZE_STEPS,
  useReadingPrefs,
  type LineSpacing,
} from "@/stores/reading-prefs";
import { useTheme } from "@/theme/ThemeProvider";

import { ReadingText } from "./ReadingText";

// «إعدادات الخط» — the reader's controls (e-reader style): size steps, line
// spacing, justification, «الافتراضي». Every change applies at once to the
// text being read; `preview` adds a sample paragraph (the settings screen —
// over an open output the output itself is the preview).

const SPACING_OPTIONS: { value: LineSpacing; label: string }[] = [
  { value: "tight", label: "متقارب" },
  { value: "normal", label: "عادي" },
  { value: "wide", label: "متباعد" },
];

const SAMPLE =
  "يلتزم صاحب العمل بدفع أجر العامل في موعد استحقاقه، ولا يجوز له أن يحسم أي مبلغ من أجره لقاء حقوق خاصة دون موافقة خطية منه، إلا في الحالات التي نص عليها النظام.";

export function FontSettingsPanel({ preview = false }: { preview?: boolean }) {
  const { colours, radius } = useTheme();
  const sizeStep = useReadingPrefs((s) => s.sizeStep);
  const spacing = useReadingPrefs((s) => s.spacing);
  const justify = useReadingPrefs((s) => s.justify);
  const update = useReadingPrefs((s) => s.update);
  const reset = useReadingPrefs((s) => s.reset);

  const last = SIZE_STEPS.length - 1;
  const isDefault =
    sizeStep === DEFAULT_READING_PREFS.sizeStep &&
    spacing === DEFAULT_READING_PREFS.spacing &&
    justify === DEFAULT_READING_PREFS.justify;

  const stepButton = (delta: -1 | 1) => {
    const disabled = delta < 0 ? sizeStep <= 0 : sizeStep >= last;
    return (
      <Pressable
        testID={delta < 0 ? "font-size-smaller" : "font-size-larger"}
        accessibilityRole="button"
        accessibilityLabel={delta < 0 ? "تصغير الخط" : "تكبير الخط"}
        accessibilityState={{ disabled }}
        disabled={disabled}
        onPress={() => update({ sizeStep: sizeStep + delta })}
        style={({ pressed }) => [
          styles.step,
          { backgroundColor: colours.surface2, borderRadius: radius.xl, opacity: disabled ? 0.4 : pressed ? 0.6 : 1 },
        ]}
      >
        {/* The glyph itself shows the direction: a small «أ» and a large one. */}
        <AppText variant={delta < 0 ? "sm" : "xl"} weight={700} align="center" maxFontSizeMultiplier={1}>
          أ
        </AppText>
      </Pressable>
    );
  };

  return (
    <View style={styles.root} testID="font-settings">
      {preview ? (
        <View style={[styles.preview, { backgroundColor: colours.surface2, borderRadius: radius.xl }]} testID="font-preview">
          <ReadingText>
            <AppText variant="read">{SAMPLE}</AppText>
          </ReadingText>
        </View>
      ) : null}

      <View style={styles.group}>
        <AppText variant="sm" weight={600} tone="secondary">
          حجم الخط
        </AppText>
        <View style={styles.sizeRow}>
          {stepButton(-1)}
          <View
            style={styles.dots}
            accessibilityRole="adjustable"
            accessibilityLabel="حجم الخط"
            accessibilityValue={{ min: 1, max: SIZE_STEPS.length, now: sizeStep + 1 }}
          >
            {SIZE_STEPS.map((_, i) => (
              <View
                key={i}
                style={[
                  styles.dot,
                  { backgroundColor: i <= sizeStep ? colours.primary : colours.borderStrong },
                  i === sizeStep && styles.dotCurrent,
                ]}
              />
            ))}
          </View>
          {stepButton(1)}
        </View>
      </View>

      <View style={styles.group}>
        <AppText variant="sm" weight={600} tone="secondary">
          تباعد الأسطر
        </AppText>
        <View accessibilityRole="radiogroup" style={[styles.segment, { backgroundColor: colours.surface2, borderRadius: radius.default }]}>
          {SPACING_OPTIONS.map((opt) => {
            const selected = opt.value === spacing;
            return (
              <Pressable
                key={opt.value}
                testID={`font-spacing-${opt.value}`}
                accessibilityRole="radio"
                accessibilityState={{ selected }}
                onPress={() => update({ spacing: opt.value })}
                style={[styles.segmentItem, { borderRadius: radius.md, backgroundColor: selected ? colours.surface1 : "transparent" }]}
              >
                <AppText variant="sm" weight={selected ? 600 : 400} align="center">
                  {opt.label}
                </AppText>
              </Pressable>
            );
          })}
        </View>
      </View>

      <View style={styles.switchRow}>
        <AppText variant="base" style={styles.switchLabel}>
          ضبط المحاذاة
        </AppText>
        <Switch
          value={justify}
          onValueChange={(v) => update({ justify: v })}
          trackColor={{ true: colours.primary, false: colours.borderStrong }}
          accessibilityLabel="ضبط المحاذاة"
          testID="font-justify"
        />
      </View>

      {isDefault ? null : <LinkText label="الافتراضي" variant="sm" onPress={reset} testID="font-reset" />}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { gap: 16, direction: "rtl" },
  preview: { padding: 16 },
  group: { gap: 8 },
  sizeRow: { flexDirection: "row", alignItems: "center", gap: 12 },
  step: { width: 56, height: 48, alignItems: "center", justifyContent: "center" },
  dots: { flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 4 },
  dot: { width: 8, height: 8, borderRadius: 4 },
  dotCurrent: { width: 14, height: 14, borderRadius: 7 },
  segment: { flexDirection: "row", padding: 4, gap: 4 },
  segmentItem: { flex: 1, minHeight: 44, paddingVertical: 8, justifyContent: "center" },
  switchRow: { flexDirection: "row", alignItems: "center", gap: 12, minHeight: 44 },
  switchLabel: { flex: 1 },
});
