import { FILE_MATCH_OPTIONS, fileMatchQuestionParts, type FileMatchDecision } from "@contracts";
import { useEffect, useRef, useState } from "react";
import { Pressable, ScrollView, StyleSheet, View } from "react-native";

import { clampMatchStep, fileMatchTitle, type FileMatchItem } from "@/attachments/file-match";
import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { Icon } from "@/components/Icon";
import { wiAlias } from "@/components/workspace/workspace-model";
import { useTheme } from "@/theme/ThemeProvider";

/** Long enough to see the choice land before the next question replaces it (web). */
const ADVANCE_DELAY_MS = 220;
const LRI = "⁦";
const PDI = "⁩";

export interface FileMatchSheetProps {
  visible: boolean;
  /**
   * One question per matched file, in this order. May GROW while open (a
   * second file matched in quick succession joins) and SHRINK (a chip removed).
   */
  items: FileMatchItem[];
  /**
   * Fired once per showing, keyed by `FileMatchItem.key`: on «تأكيد» with the
   * answers, or — closed any other way — with «رفع نسخة جديدة» for every file.
   * Nothing is reused without approval. The parent closes the sheet.
   */
  onResolve: (decisions: Record<string, FileMatchDecision>) => void;
}

/**
 * The same-file approval (my_files.md §3.8) — web FileMatchDialog in its phone
 * presentation (`mobileSheet`): one question per matched file, two answers
 * («استخدام الموجود» / «رفع نسخة جديدة»), no «أخرى» and no skip. Picking an
 * answer moves to the next file on its own; the last step confirms. The upload
 * keeps going while this is open. Mount with a `key` per showing.
 */
export function FileMatchSheet({ visible, items, onResolve }: FileMatchSheetProps) {
  const resolveAll = (decided: Record<string, FileMatchDecision>) => {
    const out: Record<string, FileMatchDecision> = {};
    for (const item of items) out[item.key] = decided[item.key] ?? "upload_new";
    onResolve(out);
  };
  return (
    // Closing without «تأكيد» = «رفع نسخة جديدة» for every file.
    <Sheet visible={visible && items.length > 0} onClose={() => resolveAll({})} testID="file-match-sheet">
      {items.length > 0 ? <MatchContent items={items} onResolve={resolveAll} /> : null}
    </Sheet>
  );
}

function MatchContent({
  items,
  onResolve,
}: {
  items: FileMatchItem[];
  onResolve: (decided: Record<string, FileMatchDecision>) => void;
}) {
  const { colours, radius } = useTheme();
  const total = items.length;
  const [stepState, setStep] = useState(0);
  // Keyed by item, not by position, so the list can grow or shrink while open.
  const [answers, setAnswers] = useState<Record<string, FileMatchDecision>>({});
  const step = clampMatchStep(stepState, total);
  const advanceTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const cancelAdvance = () => {
    if (advanceTimer.current !== null) {
      clearTimeout(advanceTimer.current);
      advanceTimer.current = null;
    }
  };
  useEffect(
    () => () => {
      if (advanceTimer.current !== null) clearTimeout(advanceTimer.current);
    },
    [],
  );

  const current = items[step];
  const parts = fileMatchQuestionParts(current.match);
  const alias = parts.wiSeq !== null ? wiAlias(parts.wiSeq) : null;
  const selection = answers[current.key] ?? null;
  const isLast = step === total - 1;
  const answeredCount = items.filter((item) => answers[item.key] !== undefined).length;
  const allAnswered = answeredCount === total;

  const goTo = (next: number) => {
    cancelAdvance();
    setStep(clampMatchStep(next, total));
  };

  const pick = (value: FileMatchDecision) => {
    cancelAdvance();
    const key = current.key;
    setAnswers((prev) => ({ ...prev, [key]: value }));
    if (!isLast) {
      advanceTimer.current = setTimeout(() => {
        advanceTimer.current = null;
        setStep((s) => Math.min(s + 1, total - 1));
      }, ADVANCE_DELAY_MS);
    }
  };

  const confirm = () => {
    cancelAdvance();
    onResolve(answers);
  };

  return (
    <View style={styles.body}>
      {/* Header — the title, then (several files) the step bars and «n من N». */}
      <View style={[styles.header, { borderBottomColor: colours.border }]}>
        <View style={styles.titleRow}>
          <Icon name="fileCheck" size={16} colour={colours.primary} />
          <AppText variant="sm" weight={600} tone="link" accessibilityRole="header" style={styles.fill}>
            {fileMatchTitle(total)}
          </AppText>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="إغلاق"
            hitSlop={10}
            onPress={() => {
              cancelAdvance();
              onResolve({});
            }}
            testID="file-match-close"
          >
            <Icon name="close" size={16} colour={colours.textMuted} />
          </Pressable>
        </View>
        {total > 1 ? (
          <View style={styles.stepsRow}>
            <View style={styles.bars}>
              {items.map((item, i) => {
                const answered = answers[item.key] !== undefined;
                return (
                  <Pressable
                    key={item.key}
                    accessibilityRole="button"
                    accessibilityLabel={`الملف ${i + 1}${answered ? " (تمت الإجابة)" : ""}`}
                    accessibilityState={{ selected: i === step }}
                    onPress={() => goTo(i)}
                    style={styles.barHit}
                  >
                    <View
                      style={[
                        styles.bar,
                        {
                          backgroundColor: answered ? colours.primary : i === step ? colours.accentLine : colours.surface3,
                        },
                      ]}
                    />
                  </Pressable>
                );
              })}
            </View>
            <AppText variant="xs" tone="muted" style={styles.tabular}>
              {`${step + 1} من ${total}`}
            </AppText>
          </View>
        ) : null}
      </View>

      {/* Body — the question, then the two answers as radio rows. */}
      <ScrollView style={styles.scroll} contentContainerStyle={styles.scrollContent}>
        <AppText variant="base" weight={600} accessibilityLiveRegion="polite" testID="file-match-question">
          {parts.lead} «<AppText variant="base" weight={600} tone="link">{parts.title}</AppText>»
          {alias ? (
            <AppText variant="sm" weight={500} tone="muted">{` ${LRI}${alias}${PDI}`}</AppText>
          ) : null}
          {parts.date ? (
            <AppText variant="base" weight={400} tone="muted">{` · ${parts.date}`}</AppText>
          ) : null}
          {` — ${parts.ask}`}
        </AppText>

        <View accessibilityRole="radiogroup" style={styles.options}>
          {FILE_MATCH_OPTIONS.map((option) => {
            const checked = selection === option.value;
            return (
              <Pressable
                key={option.value}
                accessibilityRole="radio"
                accessibilityState={{ checked }}
                accessibilityLabel={option.label}
                accessibilityHint={option.description}
                onPress={() => pick(option.value)}
                testID={`file-match-${option.value}`}
                style={({ pressed }) => [
                  styles.option,
                  {
                    borderRadius: radius.xl,
                    borderColor: checked ? colours.primary : colours.border,
                    backgroundColor: checked ? colours.accentSoft : pressed ? colours.surface2 : "transparent",
                  },
                ]}
              >
                <View
                  style={[
                    styles.radio,
                    {
                      borderColor: checked ? colours.primary : colours.borderStrong,
                      backgroundColor: checked ? colours.primary : colours.canvas,
                    },
                  ]}
                >
                  {checked ? <Icon name="check" size={11} colour={colours.primaryFg} /> : null}
                </View>
                <View style={styles.fill}>
                  <AppText variant="sm" weight={500}>
                    {option.label}
                  </AppText>
                  {option.description ? (
                    <AppText variant="xs" tone="muted">
                      {option.description}
                    </AppText>
                  ) : null}
                </View>
              </Pressable>
            );
          })}
        </View>
      </ScrollView>

      {/* Footer — back at the start, the forward action at the end. No skip. */}
      <View style={[styles.footer, { borderTopColor: colours.border }]}>
        {step > 0 ? (
          <View style={styles.footerButton}>
            <Button label="السابق" variant="ghost" onPress={() => goTo(step - 1)} testID="file-match-back" />
          </View>
        ) : null}
        {isLast && total > 1 ? (
          <AppText variant="xs" tone="muted" style={[styles.fill, styles.tabular]}>
            {`أجبت عن ${answeredCount} من ${total}`}
          </AppText>
        ) : (
          <View style={styles.fill} />
        )}
        <View style={styles.footerButton}>
          {isLast ? (
            <Button label="تأكيد" onPress={confirm} disabled={!allAnswered} testID="file-match-confirm" />
          ) : (
            <Button
              label="التالي"
              variant={selection !== null ? "primary" : "secondary"}
              onPress={() => goTo(step + 1)}
              disabled={selection === null}
              testID="file-match-next"
            />
          )}
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  body: { maxHeight: 560 },
  header: { paddingHorizontal: 12, paddingBottom: 10, borderBottomWidth: StyleSheet.hairlineWidth, gap: 8 },
  titleRow: { flexDirection: "row", alignItems: "center", gap: 6 },
  stepsRow: { flexDirection: "row", alignItems: "center", gap: 12 },
  bars: { flex: 1, flexDirection: "row", alignItems: "center", gap: 4 },
  barHit: { flex: 1, paddingVertical: 8 },
  bar: { height: 6, borderRadius: 3 },
  tabular: { fontVariant: ["tabular-nums"] },
  scroll: { flexGrow: 0 },
  scrollContent: { paddingHorizontal: 12, paddingVertical: 14, gap: 12 },
  options: { gap: 8 },
  option: { flexDirection: "row", alignItems: "flex-start", gap: 12, borderWidth: 1, paddingHorizontal: 14, paddingVertical: 12 },
  radio: { width: 20, height: 20, borderRadius: 10, borderWidth: 1, marginTop: 2, alignItems: "center", justifyContent: "center" },
  footer: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 12, paddingTop: 10, borderTopWidth: StyleSheet.hairlineWidth },
  footerButton: { minWidth: 104 },
  fill: { flex: 1 },
});
