import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import {
  AccessibilityInfo,
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  TextInput,
  useWindowDimensions,
  View,
} from "react-native";
import { KeyboardController, useReanimatedKeyboardAnimation } from "react-native-keyboard-controller";
import Animated, { useAnimatedStyle, useSharedValue, withTiming } from "react-native-reanimated";

import { FOLLOW_UP_COPY, type FollowUpQuestion } from "@contracts";

import { attachmentGate, useFollowUpAttachments, useOcrPreviews } from "@/attachments/hooks";
import { MAX_ATTACHMENTS, MSG_TOO_MANY, validatePicks } from "@/attachments/limits";
import { pickDocuments, PickerDenied, pickPhotos, takePhoto } from "@/attachments/pickers";
import type { PendingAttachment } from "@/attachments/upload-manager";
import { followUpUploads, followUpUploadScope } from "@/attachments/uploader";
import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { IconButton } from "@/components/IconButton";
import {
  answerTextLimit,
  currentFollowUpQuestion,
  dismissedParkIds,
  followUpSessionReducer,
  isFollowUpSessionOver,
  MAX_DOCUMENTS_PER_QUESTION,
  opensWithTextField,
  resolveFollowUpSession,
  startFollowUpSession,
  type FollowUpDocuments,
  type FollowUpSessionAction,
} from "@/follow-up/model";
import type { FollowUpSendFiles, FollowUpSendOutcome } from "@/follow-up/use-follow-ups";
import { fontFamilyFor } from "@/theme/fonts";
import { useTheme } from "@/theme/ThemeProvider";
import { MAX_FONT_SCALE, typeVariants } from "@/theme/typography";

import { AttachmentChips } from "../composer/AttachmentChips";
import { AttachSheet, type AttachSource } from "../composer/AttachSheet";
import { MSG_PICKER_FAILED } from "../Composer";

// «أسئلة المتابعة» — the sheet over the composer (plan
// search_assessor_threads.md §15.2; the owner's reference:
// .claude/plans/assets/follow_up_sheet_reference.jpg, mirrored for RTL).
//
// One question at a time: «1 من n» and the «حاسم» tag over the question in
// large text, ✕ in the corner; numbered choices (number box · bold title ·
// grey line, hairlines between) — one tap answers and moves on; the bottom row
// is the «أخرى» field (pencil) and the «تخطي» pill, which turns into «التالي»
// / «إرسال» once there is something to send. No microphone (D24).
//   fact      → nothing to tap: the field is the answer (D25)
//   document  → «إرفاق ملف» through the composer's pickers and upload path
//               (own chips, with progress); «التالي» moves on while they
//               upload. «من ملفاتي» is not on the phone yet (owner).
// After the last question ONE message carries every answer — the sheet waits
// for the uploads first; nothing answered → the open ones are parked without a
// message. ✕ leaves the questions open (only the ones already skipped are
// parked) and drops what was answered so far.
//
// A view INSIDE the chat's keyboard-sticky bar, not a RN Modal: it sits where
// the composer is and rides the keyboard with it on both platforms, the
// conversation above stays readable, and nothing collides with the output
// sheet that opens with the same reply (a Modal; this is simply under it).

const SLIDE_MS = 260;
/** Of the window, with the keyboard down (owner 12-13: at most a third). */
const CLOSED_MAX_FRACTION = 0.33;
const MIN_HEIGHT = 168;
const OUTER_MARGIN = 8;
const BOX = 24;

const MSG_QUESTION_FILES_MAX = `الحد الأقصى ${MAX_DOCUMENTS_PER_QUESTION} ملفات لكل سؤال`;
const MSG_UPLOADING = "جارٍ رفع الملفات…";
const MSG_SENDING = "جارٍ الإرسال…";
const MSG_UPLOAD_FAILED = "تعذّر رفع بعض الملفات — أعد المحاولة، أو أكمل بدونها.";

const NO_CHIPS: PendingAttachment[] = [];

export interface FollowUpSheetProps {
  conversationId: string;
  /** What this opening asks (a snapshot — mount the sheet keyed per opening). */
  questions: FollowUpQuestion[];
  /** This conversation has a send in flight (the asking reply's own stream
   *  may still be closing): the answer message waits for it. */
  running: boolean;
  /** Close without sending (✕). */
  onClose: () => void;
  onSend: (outcome: FollowUpSendOutcome, files: FollowUpSendFiles) => void;
  /** «تخطي» with nothing to send: these become pending. */
  onPark: (questionIds: string[]) => void;
  /** The field's focus (and press) / blur — the chat list follows the keyboard
   *  only while one of its own inputs holds it (chat/keyboard-freeze.ts). */
  onInputFocus: () => void;
  onInputBlur: () => void;
  /** What must stay clear above the sheet (status bar + header). */
  topReserve: number;
  /** The safe area under the sheet (the sticky bar's own spacer). */
  bottomInset: number;
}

export function FollowUpSheet({
  conversationId,
  questions,
  running,
  onClose,
  onSend,
  onPark,
  onInputFocus,
  onInputBlur,
  topReserve,
  bottomInset,
}: FollowUpSheetProps) {
  const { colours, radius, shadows } = useTheme();
  const { height: windowHeight } = useWindowDimensions();

  const [session, dispatch] = useReducer(followUpSessionReducer, questions, startFollowUpSession);
  const [text, setText] = useState("");
  const [attachOpen, setAttachOpen] = useState(false);
  const [attachError, setAttachError] = useState<string | null>(null);
  const question = currentFollowUpQuestion(session);
  const over = isFollowUpSessionOver(session);
  const total = session.questions.length;

  // ---- files of the document questions (their own chips) ----
  const documentIds = useMemo(
    () => session.questions.filter((q) => q.kind === "document").map((q) => q.question_id),
    [session.questions],
  );
  const chipsByQuestion = useFollowUpAttachments(conversationId, documentIds);
  const allChips = useMemo(() => documentIds.flatMap((id) => chipsByQuestion[id] ?? NO_CHIPS), [documentIds, chipsByQuestion]);
  // A skipped document question sends nothing — its files do not hold the message.
  const sendChips = useMemo(
    () => documentIds.filter((id) => !session.skipped.includes(id)).flatMap((id) => chipsByQuestion[id] ?? NO_CHIPS),
    [documentIds, session.skipped, chipsByQuestion],
  );
  const ocrPreviews = useOcrPreviews(allChips);
  const uploading = attachmentGate(sendChips).uploading;
  const anyFailed = sendChips.some((c) => c.status === "failed");

  // ---- the end: ONE message, or park, or nothing ----
  const outcome = useMemo(() => {
    if (!over) return null;
    const documents: Record<string, FollowUpDocuments> = {};
    for (const id of documentIds) {
      if (session.skipped.includes(id)) continue;
      const done = (chipsByQuestion[id] ?? NO_CHIPS).filter((c) => c.status === "completed" && c.itemId);
      documents[id] = { ids: done.map((c) => c.itemId as string), names: done.map((c) => c.displayName ?? c.name) };
    }
    return resolveFollowUpSession(session, documents);
  }, [over, documentIds, session, chipsByQuestion]);

  const finished = useRef(false);
  const finish = useCallback(() => {
    if (finished.current || !outcome) return;
    finished.current = true;
    if (outcome.kind !== "send") {
      if (outcome.kind === "park") onPark(outcome.questionIds);
      onClose();
      return;
    }
    const sentIds = new Set(outcome.attachmentIds);
    const taken = documentIds
      .filter((id) => outcome.answeredIds.includes(id))
      .map((id) => followUpUploads.takeForSend(followUpUploadScope(conversationId, id)));
    onSend(outcome, {
      optimisticAttachments: taken.flatMap((t) => t.optimisticAttachments).filter((a) => sentIds.has(a.document_id)),
      release: () => taken.forEach((t) => t.release()),
    });
  }, [outcome, documentIds, conversationId, onSend, onPark, onClose]);

  // After the last question: wait for the uploads (and for the asking reply's
  // stream to close), then send. A failed upload waits for the user instead.
  useEffect(() => {
    if (!outcome || uploading || anyFailed) return;
    if (outcome.kind === "send" && running) return;
    finish();
  }, [outcome, uploading, anyFailed, running, finish]);

  // ✕ — or the sheet going away for any other reason — before the end: what
  // was skipped so far is parked, the rest stays open.
  const latest = useRef({ session, onPark });
  useEffect(() => {
    latest.current = { session, onPark };
  }, [session, onPark]);
  const flush = useCallback(() => {
    if (finished.current) return;
    latest.current.onPark(dismissedParkIds(latest.current.session));
  }, []);
  useEffect(() => flush, [flush]);

  // ---- moving on ----
  // The keyboard goes down first when the next question has something to tap
  // (it stays up from one typed answer to the next); the question changes
  // after it — a commit right before a keyboard move can cost the sticky bar
  // its animation on iOS (keyboard-controller docs).
  const advancing = useRef(false);
  const advance = useCallback(
    (action: FollowUpSessionAction) => {
      if (advancing.current) return;
      const next = session.questions[session.index + 1];
      const keepKeyboard = next !== undefined && opensWithTextField(next);
      const apply = () => {
        advancing.current = false;
        setText("");
        setAttachError(null);
        dispatch(action);
      };
      if (!keepKeyboard && KeyboardController.isVisible()) {
        advancing.current = true;
        void KeyboardController.dismiss().then(apply, apply);
        return;
      }
      apply();
    },
    [session.questions, session.index],
  );

  // ✕ with the keyboard up: the keyboard first — a focused field that simply
  // disappears can hand its focus (and the keyboard) to the composer on Android.
  const close = useCallback(() => {
    if (KeyboardController.isVisible()) void KeyboardController.dismiss().then(onClose, onClose);
    else onClose();
  }, [onClose]);

  // ---- «إرفاق ملف» ----
  const onPick = useCallback(
    async (source: AttachSource) => {
      if (!question || source === "library") return;
      const scope = followUpUploadScope(conversationId, question.question_id);
      const mine = followUpUploads.list(scope).length;
      const remaining = Math.min(MAX_DOCUMENTS_PER_QUESTION - mine, MAX_ATTACHMENTS - allChips.length);
      const tooMany = mine >= MAX_DOCUMENTS_PER_QUESTION ? MSG_QUESTION_FILES_MAX : MSG_TOO_MANY;
      setAttachError(null);
      if (remaining <= 0) {
        setAttachError(tooMany);
        return;
      }
      try {
        const picked =
          source === "files" ? await pickDocuments() : source === "photos" ? await pickPhotos(remaining) : await takePhoto();
        if (picked.length === 0) return;
        // One bad file refuses the whole selection (the composer's rule).
        const invalid = picked.length > remaining ? MSG_QUESTION_FILES_MAX : validatePicks(allChips.length, picked);
        if (invalid) {
          setAttachError(invalid);
          return;
        }
        followUpUploads.add(scope, picked);
      } catch (err) {
        setAttachError(err instanceof PickerDenied ? err.message : MSG_PICKER_FAILED);
      }
    },
    [question, conversationId, allChips.length],
  );
  const scopeOfChip = useCallback((id: string) => allChips.find((c) => c.id === id)?.conversationId ?? null, [allChips]);
  const onRemoveChip = useCallback(
    (id: string) => {
      const scope = scopeOfChip(id);
      if (scope) followUpUploads.remove(scope, id);
    },
    [scopeOfChip],
  );
  const onRetryChip = useCallback(
    (id: string) => {
      const scope = scopeOfChip(id);
      if (scope) followUpUploads.retry(scope, id);
    },
    [scopeOfChip],
  );

  // ---- slides up on its own ----
  // 1 = below the screen, 0 = in place. Physical: transforms are never mirrored.
  const offset = useSharedValue(1);
  useEffect(() => {
    offset.set(withTiming(0, { duration: SLIDE_MS }));
  }, [offset]);
  const closedCap = Math.round(windowHeight * CLOSED_MAX_FRACTION);
  const slide = useAnimatedStyle(() => ({ transform: [{ translateY: offset.get() * (closedCap + 48) }] }));
  // Never taller than the room between the header and the keyboard: the cap
  // follows the keyboard on the UI thread (no state — see `advance`).
  const keyboard = useReanimatedKeyboardAnimation();
  const cap = useAnimatedStyle(() => {
    const lifted = Math.max(0, Math.abs(keyboard.height.get()) - bottomInset);
    const room = windowHeight - topReserve - bottomInset - lifted - OUTER_MARGIN * 2;
    return { maxHeight: Math.max(MIN_HEIGHT, Math.min(closedCap, room)) };
  });

  // A sheet that arrives unasked says so to a screen reader.
  useEffect(() => {
    AccessibilityInfo.announceForAccessibility(FOLLOW_UP_COPY.line);
  }, []);

  const questionChips = question?.kind === "document" ? (chipsByQuestion[question.question_id] ?? NO_CHIPS) : NO_CHIPS;
  const trimmed = text.trim();
  // Something to send for this question: typed text, or a file on its way.
  const canAdvance = trimmed.length > 0 || questionChips.some((c) => c.status !== "failed");
  const isLast = session.index === total - 1;
  const actionLabel = canAdvance ? (isLast ? FOLLOW_UP_COPY.send : FOLLOW_UP_COPY.next) : FOLLOW_UP_COPY.skip;

  return (
    <Animated.View style={[styles.outer, slide]} testID="follow-up-sheet">
      <Animated.View
        style={[
          styles.card,
          {
            backgroundColor: colours.surface1,
            borderColor: colours.border,
            borderRadius: radius["2xl"],
            boxShadow: shadows.shadowLg,
          },
          cap,
        ]}
      >
        {question ? (
          <>
            {/* Keyed: every question starts at its top. */}
            <ScrollView
              key={question.question_id}
              style={styles.scroll}
              contentContainerStyle={styles.scrollContent}
              keyboardShouldPersistTaps="handled"
              showsVerticalScrollIndicator={false}
            >
              {total > 1 || question.priority === 3 ? (
                <View style={styles.meta}>
                  {total > 1 ? (
                    <AppText variant="xs" tone="muted" style={styles.tabular} testID="follow-up-counter">
                      {FOLLOW_UP_COPY.counter(session.index + 1, total)}
                    </AppText>
                  ) : null}
                  {question.priority === 3 ? (
                    <View style={[styles.tag, { backgroundColor: colours.warningBg, borderRadius: radius.full }]}>
                      <AppText variant="xs" weight={600} style={{ color: colours.warningFg }} testID="follow-up-critical">
                        {FOLLOW_UP_COPY.critical}
                      </AppText>
                    </View>
                  ) : null}
                </View>
              ) : null}
              <AppText variant="base" weight={600} accessibilityRole="header" style={styles.question} testID="follow-up-question">
                {question.text}
              </AppText>

              {question.options.length > 0 ? (
                <View style={styles.choices}>
                  {question.options.map((option, i) => (
                    <Pressable
                      key={`${i}:${option.label}`}
                      testID={`follow-up-choice-${i + 1}`}
                      accessibilityRole="button"
                      accessibilityLabel={option.description ? `${option.label} — ${option.description}` : option.label}
                      onPress={() => advance({ type: "choose", label: option.label })}
                      style={({ pressed }) => [
                        styles.choice,
                        i > 0 && { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colours.border },
                        pressed && { backgroundColor: colours.surface2, borderRadius: radius.default },
                      ]}
                    >
                      <View style={[styles.box, { backgroundColor: colours.surface2, borderRadius: radius.default }]}>
                        <AppText variant="xs" weight={600} tone="muted" style={styles.tabular}>
                          {i + 1}
                        </AppText>
                      </View>
                      <View style={styles.choiceText}>
                        <AppText variant="sm" weight={700}>
                          {option.label}
                        </AppText>
                        {option.description ? (
                          <AppText variant="xs" tone="muted">
                            {option.description}
                          </AppText>
                        ) : null}
                      </View>
                    </Pressable>
                  ))}
                </View>
              ) : null}

              {question.kind === "document" ? (
                <View style={styles.choices}>
                  <Pressable
                    testID="follow-up-attach"
                    accessibilityRole="button"
                    accessibilityLabel={question.document ? `${FOLLOW_UP_COPY.attach} — ${question.document}` : FOLLOW_UP_COPY.attach}
                    onPress={() => setAttachOpen(true)}
                    style={({ pressed }) => [
                      styles.choice,
                      pressed && { backgroundColor: colours.surface2, borderRadius: radius.default },
                    ]}
                  >
                    <View style={[styles.box, { backgroundColor: colours.surface2, borderRadius: radius.default }]}>
                      <Icon name="attachFile" size={16} colour={colours.primary} />
                    </View>
                    <View style={styles.choiceText}>
                      <AppText variant="sm" weight={700}>
                        {FOLLOW_UP_COPY.attach}
                      </AppText>
                      {question.document ? (
                        <AppText variant="xs" tone="muted">
                          {question.document}
                        </AppText>
                      ) : null}
                    </View>
                  </Pressable>
                  <AttachmentChips chips={questionChips} onRemove={onRemoveChip} onRetry={onRetryChip} ocrPreviews={ocrPreviews} />
                  {attachError ? (
                    <AppText variant="xs" tone="destructive" testID="follow-up-attach-error">
                      {attachError}
                    </AppText>
                  ) : null}
                </View>
              ) : null}
            </ScrollView>

            <View style={[styles.bottom, { borderTopColor: colours.border }]}>
              <View style={[styles.box, styles.bottomBox, { backgroundColor: colours.surface2, borderRadius: radius.default }]}>
                <Icon name="edit" size={15} colour={colours.textMuted} />
              </View>
              {/* Never remounted between questions: a keyboard that is up stays
                  up from one typed answer to the next. Alignment is physical on
                  purpose (TextField.tsx). No state in onFocus (see `advance`). */}
              <TextInput
                testID="follow-up-other-input"
                value={text}
                onChangeText={setText}
                onFocus={onInputFocus}
                onPressIn={onInputFocus}
                onBlur={onInputBlur}
                multiline
                maxLength={answerTextLimit(question, total)}
                maxFontSizeMultiplier={MAX_FONT_SCALE}
                placeholder={opensWithTextField(question) ? FOLLOW_UP_COPY.otherPlaceholder : FOLLOW_UP_COPY.other}
                placeholderTextColor={colours.textSubtle}
                accessibilityLabel={opensWithTextField(question) ? FOLLOW_UP_COPY.otherPlaceholder : FOLLOW_UP_COPY.other}
                textAlignVertical="center"
                style={[styles.input, typeVariants.base, { fontFamily: fontFamilyFor[400], color: colours.textPrimary }]}
              />
              <Pressable
                testID="follow-up-action"
                accessibilityRole="button"
                accessibilityLabel={actionLabel}
                hitSlop={4}
                onPress={() => advance(canAdvance ? { type: "next", text } : { type: "skip" })}
                style={({ pressed }) => [
                  styles.action,
                  {
                    borderRadius: radius.full,
                    borderColor: canAdvance ? colours.primary : colours.borderStrong,
                    backgroundColor: canAdvance ? colours.primary : "transparent",
                    opacity: pressed ? 0.7 : 1,
                  },
                ]}
              >
                {/* Keyed by its text: a shrink-wrapped Naskh label can keep a
                    stale width on Android when only the text changes. */}
                <AppText key={actionLabel} variant="sm" weight={700} style={{ color: canAdvance ? colours.primaryFg : colours.textPrimary }}>
                  {actionLabel}
                </AppText>
              </Pressable>
            </View>
          </>
        ) : (
          <View style={styles.finishing} testID="follow-up-finishing">
            <View style={styles.finishingHead}>
              {anyFailed && !uploading ? (
                <Icon name="error" size={18} colour={colours.destructive} />
              ) : (
                <ActivityIndicator size="small" color={colours.primary} />
              )}
              <AppText variant="base" weight={600} style={styles.finishingText}>
                {uploading ? MSG_UPLOADING : anyFailed ? MSG_UPLOAD_FAILED : MSG_SENDING}
              </AppText>
            </View>
            <AttachmentChips chips={sendChips} onRemove={onRemoveChip} onRetry={onRetryChip} ocrPreviews={ocrPreviews} />
            {anyFailed && !uploading ? (
              <Pressable
                testID="follow-up-finish"
                accessibilityRole="button"
                accessibilityLabel={outcome?.kind === "send" ? FOLLOW_UP_COPY.send : FOLLOW_UP_COPY.skip}
                accessibilityState={{ disabled: running }}
                disabled={running}
                onPress={finish}
                style={({ pressed }) => [
                  styles.action,
                  styles.finishAction,
                  { borderRadius: radius.full, borderColor: colours.primary, backgroundColor: colours.primary, opacity: running ? 0.5 : pressed ? 0.7 : 1 },
                ]}
              >
                <AppText variant="base" weight={600} tone="onPrimary">
                  {outcome?.kind === "send" ? FOLLOW_UP_COPY.send : FOLLOW_UP_COPY.skip}
                </AppText>
              </Pressable>
            ) : null}
          </View>
        )}

        {/* Pinned in the corner (the question's lines keep clear of it). */}
        <View style={styles.close}>
          <IconButton
            icon="close"
            label={FOLLOW_UP_COPY.close}
            size={18}
            colour={colours.textMuted}
            onPress={close}
            testID="follow-up-close"
          />
        </View>
      </Animated.View>

      <AttachSheet
        visible={attachOpen}
        onClose={() => setAttachOpen(false)}
        onPick={(source) => void onPick(source)}
        canAttach
        libraryEnabled={false}
      />
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  outer: { paddingHorizontal: 12, paddingBottom: OUTER_MARGIN },
  card: { borderWidth: StyleSheet.hairlineWidth },
  // Shrinks (and scrolls) when the cap is reached; never grows past its content.
  scroll: { flexGrow: 0, flexShrink: 1 },
  // Compact like the web sheet (80d32f5): smaller type and spacing.
  scrollContent: { paddingHorizontal: 16, paddingTop: 12, paddingBottom: 6 },
  // 40 = the ✕'s column: neither the counter nor any line of the question runs under it.
  meta: { flexDirection: "row", alignItems: "center", gap: 8, minHeight: 24, marginBottom: 2, paddingEnd: 40 },
  tag: { paddingHorizontal: 8, paddingVertical: 1 },
  tabular: { fontVariant: ["tabular-nums"] },
  question: { paddingEnd: 40 },
  choices: { marginTop: 6 },
  // The pressed tint reaches a little past the text on both sides.
  // minHeight 44 keeps a full-size touch target.
  choice: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    minHeight: 44,
    paddingVertical: 6,
    paddingHorizontal: 8,
    marginHorizontal: -8,
  },
  box: { width: BOX, height: BOX, alignItems: "center", justifyContent: "center" },
  // flex: 1 — never shrink-wrapped (Naskh clipping at large font scales, QA F3).
  choiceText: { flex: 1 },
  bottom: {
    flexDirection: "row",
    alignItems: "flex-end",
    gap: 10,
    paddingHorizontal: 16,
    paddingVertical: 8,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  // Centred on a one-line field (36 high), at the bottom of a taller one.
  bottomBox: { marginBottom: 6 },
  input: {
    flex: 1,
    minHeight: 36,
    maxHeight: 112,
    paddingTop: 5,
    paddingBottom: 5,
    textAlign: "right",
    writingDirection: "rtl",
  },
  action: {
    minWidth: 68,
    height: 36,
    paddingHorizontal: 14,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  finishing: { paddingHorizontal: 16, paddingTop: 12, paddingBottom: 12, gap: 8 },
  finishingHead: { flexDirection: "row", alignItems: "center", gap: 10, minHeight: 28, paddingEnd: 40 },
  finishingText: { flex: 1 },
  finishAction: { alignSelf: "flex-start", marginTop: 4 },
  close: { position: "absolute", top: 2, end: 2 },
});
