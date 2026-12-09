import type { FileMatch, FileMatchDecision } from "@contracts";
import { forwardRef, useCallback, useEffect, useState, type ReactNode } from "react";
import { Pressable, StyleSheet, TextInput, View } from "react-native";

import { attachmentGate, useConversationAttachments, useOcrPreviews } from "@/attachments/hooks";
import { MSG_LIBRARY_NEEDS_CONVERSATION, planLibraryPicks, type LibraryFilePick } from "@/attachments/library";
import { MAX_ATTACHMENTS, MSG_TOO_MANY, validatePicks, type PickedFile } from "@/attachments/limits";
import { pickDocuments, PickerDenied, pickPhotos, takePhoto } from "@/attachments/pickers";
import { useFileMatchQueue } from "@/attachments/use-file-match-queue";
import { attachmentUploads } from "@/attachments/uploader";
import type { SheetAction } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { Icon } from "@/components/Icon";
import { LRI, PDI } from "@/components/markdown/links";
import { useFilesEnabled } from "@/files/use-files";
import { useIapEntryVisible } from "@/purchases/entry";
import { openPaywall } from "@/purchases/open-paywall";
import { formatNumber } from "@/lib/format";
import { modalCoordinator } from "@/lib/modal-coordinator";
import { fontFamilyFor } from "@/theme/fonts";
import { useTheme } from "@/theme/ThemeProvider";
import { typeVariants } from "@/theme/typography";

import { AttachmentChips } from "./composer/AttachmentChips";
import { AttachSheet, type AttachSource } from "./composer/AttachSheet";
import { FileMatchSheet } from "./composer/FileMatchSheet";
import { LibraryFileSheet } from "./composer/LibraryFileSheet";
import { MAX_MESSAGE_CHARS } from "./UserBubble";

// M7 — the composer. Multiline; Enter inserts a newline (touch rule, web
// ChatInput.tsx:405-416) — the button is the only way to send. Send ↔ Stop
// while THIS conversation answers (Stop = detach; the run still finishes and
// the answer arrives — plan X5). 10,000 chars. Locked at the plan's parallel
// cap. The AI footer (owner decision D1) sits under it, always.
//
// Text alignment is physical on purpose (see TextField.tsx): TextInput's
// textAlign is absolute on both platforms.
//
// F4 — «+» opens the attach sheet (ملف / الصور / الكاميرا + the screen's extra
// rows); chips sit above the input. Send is blocked while any chip uploads and
// possible with completed chips alone (the engine then sends «مرفق» as the
// text). In c/new a pick first asks the screen to create the conversation
// (`onRequireConversation`, web create-on-attach) and uploads there. The
// screen's قالب / مدونة pills ride in `extraChips`; `sendableWithoutText` /
// `blockSend` fold them into the same send gate.
//
// «الملفات» (web parity plan 10, only while `useFilesEnabled()`): the sheet's
// «من الملفات» opens the library list — a pick becomes a chip attached by the
// from-file call (#11). A file picked in an existing conversation is checked
// against the library beside its upload; a copy already in this conversation
// is PROPOSED in the same-file popup, never switched silently (#12). PDF chips
// say how many pages OCR will read when the allowance does not cover them (#20).

export const AI_FOOTER = "ريحان مساعد بالذكاء الاصطناعي وقد يخطئ — تحقق من المصادر";
const COUNTER_FROM = 9_000;  // «9,500 / 10,000» kept LTR inside the RTL line

export const DEMO_COMPOSER_HINT = "هذه محادثة تجريبية للاطّلاع";
export const DEMO_COMPOSER_CTA = "ابدأ محادثة جديدة";

// Web ChatInput.tsx:870 (no create-on-attach handler).
const MSG_NEEDS_CONVERSATION = "ابدأ محادثة أولاً قبل إضافة المرفقات";
export const MSG_PICKER_FAILED = "تعذّر فتح الملفات — حاول مجدداً";

export interface ComposerProps {
  value: string;
  onChangeText: (text: string) => void;
  onSend: () => void;
  onStop: () => void;
  /** This conversation has a send in flight → Stop instead of send. */
  running: boolean;
  /** Another conversation fills the plan's parallel cap. */
  atParallelCap: boolean;
  parallelCap: number | null;
  /** Briefly true while `c/new` creates the conversation. */
  busy?: boolean;
  /** Shared demo conversation: read-only hint instead of the input. */
  demo?: boolean;
  onStartNewChat?: () => void;
  /** Attachments: the conversation the chips belong to (`null` = c/new).
   *  Omitted ⇒ no «+» at all. */
  conversationId?: string | null;
  /** c/new: create the conversation (and switch to it); resolves its id, or
   *  null when creation failed (the screen shows why). */
  onRequireConversation?: () => Promise<string | null>;
  /** More rows for the «+» sheet (قالب، مدونة، مستوى التفصيل…). */
  attachActions?: SheetAction[];
  /** More pills above the input, before the attachment chips (قالب / مدونة). */
  extraChips?: ReactNode;
  /** Something outside the text makes the message sendable (a template, a
   *  ready blog) — like completed attachment chips. */
  sendableWithoutText?: boolean;
  /** Something outside the text is still loading (a blog import) — no send. */
  blockSend?: boolean;
  /** Bumped when the screen adds a قالب or مدونة — clears the attachment
   *  error line like the web's `setValidationError(null)` on those picks. */
  errorResetKey?: number;
  /** The input's focus / press / blur (the chat list follows the keyboard only
   *  while the composer owns it — chat/keyboard-freeze.ts). A press matters on
   *  its own: Android's back key hides the keyboard but keeps the focus, so
   *  the next tap reopens it without a focus event. */
  onFocus?: () => void;
  onPressIn?: () => void;
  onBlur?: () => void;
}

export const Composer = forwardRef<TextInput, ComposerProps>(function Composer(
  {
    value,
    onChangeText,
    onSend,
    onStop,
    running,
    atParallelCap,
    parallelCap,
    busy = false,
    demo = false,
    onStartNewChat,
    conversationId,
    onRequireConversation,
    attachActions,
    extraChips,
    sendableWithoutText = false,
    blockSend = false,
    errorResetKey = 0,
    onFocus,
    onPressIn,
    onBlur,
  },
  ref,
) {
  const { colours, radius } = useTheme();
  const iapEntryVisible = useIapEntryVisible();

  // ---- attachments (F4) ----
  const attachEnabled = conversationId !== undefined;
  const chips = useConversationAttachments(conversationId ?? null);
  const gate = attachmentGate(chips);
  const ocrPreviews = useOcrPreviews(chips);
  const filesEnabled = useFilesEnabled();
  const [sheetOpen, setSheetOpen] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  // The web's one `validationError` line (ChatInput.tsx): cleared when files
  // are picked again, on a قالب / مدونة pick (`errorResetKey`) and on send —
  // never left standing until the screen is left (QA F6).
  const [attachError, setAttachError] = useState<string | null>(null);
  const [seenResetKey, setSeenResetKey] = useState(errorResetKey);
  if (seenResetKey !== errorResetKey) {
    setSeenResetKey(errorResetKey);
    setAttachError(null);
  }
  const canAttach = attachEnabled && (!!conversationId || !!onRequireConversation);

  const addPicked = useCallback(
    async (picked: PickedFile[]) => {
      if (picked.length === 0) return;
      // The web's up-front check: one bad file refuses the whole selection,
      // and c/new never creates a conversation for an invalid one.
      const invalid = validatePicks(chips.length, picked);
      if (invalid) {
        setAttachError(invalid);
        return;
      }
      setAttachError(null);
      let id = conversationId ?? null;
      if (!id) {
        if (!onRequireConversation) {
          setAttachError(MSG_NEEDS_CONVERSATION);
          return;
        }
        id = await onRequireConversation();
        if (!id) return;
        // A conversation created for this pick holds no files: nothing to match.
        attachmentUploads.add(id, picked);
        return;
      }
      attachmentUploads.add(id, picked, { matchExisting: true });
    },
    [chips.length, conversationId, onRequireConversation],
  );

  // «+» → «من الملفات» (web queueLibraryFiles): dedup against the chips already
  // holding the same file, share the 5-file cap with uploads, and ride the
  // create-on-attach flow on c/new.
  const onPickLibrary = useCallback(
    async (pick: LibraryFilePick) => {
      const plan = planLibraryPicks(chips, [pick]);
      if (plan.kind === "nothing") return;
      if (plan.kind === "error") {
        setAttachError(plan.error);
        return;
      }
      setAttachError(null);
      let id = conversationId ?? null;
      let picks = plan.picks;
      if (!id) {
        if (!onRequireConversation) {
          setAttachError(MSG_LIBRARY_NEEDS_CONVERSATION);
          return;
        }
        id = await onRequireConversation();
        if (!id) return;
        // Picks made while c/new was still creating all land on that one new
        // conversation (web: deduped against its carry slot) — check them
        // against the chips the earlier pick already put there.
        const landed = planLibraryPicks(attachmentUploads.list(id), picks);
        if (landed.kind === "error") setAttachError(landed.error);
        if (landed.kind !== "attach") return;
        picks = landed.picks;
      }
      attachmentUploads.addFromLibrary(id, picks);
    },
    [chips, conversationId, onRequireConversation],
  );

  // ---- same-file approval (#12) ----
  const isStillPending = useCallback(
    (key: string) => (conversationId ? attachmentUploads.isOpenForMatch(conversationId, key) : false),
    [conversationId],
  );
  const applyMatchDecision = useCallback(
    (key: string, match: FileMatch, decision: FileMatchDecision) => {
      if (conversationId) attachmentUploads.applyMatchDecision(conversationId, key, match, decision);
    },
    [conversationId],
  );
  const matchQueue = useFileMatchQueue({
    enabled: filesEnabled,
    conversationId: conversationId ?? null,
    isStillPending,
    onDecision: applyMatchDecision,
  });
  const { check: checkForMatch, dismissAll: dismissMatchPopup, drop: dropMatchQuestion } = matchQueue;
  // A prepared pick registers its question in the manager; ask it here, beside
  // the upload (never before it).
  useEffect(() => {
    if (!filesEnabled || !conversationId || chips.length === 0) return;
    for (const c of attachmentUploads.takeMatchChecks(conversationId)) checkForMatch(c.id, c.request);
  }, [chips, filesEnabled, conversationId, checkForMatch]);
  // An open popup belongs to this conversation's chips (web: dismissed on
  // navigation) — closing it keeps every new upload.
  useEffect(() => () => dismissMatchPopup(), [conversationId, dismissMatchPopup]);
  // The popup presents itself unasked: only once no other sheet is up or
  // dismissing (iOS refuses a modal over a dismissing one).
  const matchWanted = filesEnabled && matchQueue.items.length > 0;
  const matchKey = matchQueue.dialogKey;
  const [presentedMatchKey, setPresentedMatchKey] = useState<string | null>(null);
  useEffect(() => {
    if (!matchWanted) return undefined;
    return modalCoordinator.whenClear(() => setPresentedMatchKey(matchKey));
  }, [matchWanted, matchKey]);
  const matchVisible = matchWanted && presentedMatchKey === matchKey;

  const onPick = useCallback(
    async (source: AttachSource) => {
      setAttachError(null);
      if (source === "library") {
        setLibraryOpen(true);
        return;
      }
      const remaining = MAX_ATTACHMENTS - chips.length;
      if (remaining <= 0) {
        setAttachError(MSG_TOO_MANY);
        return;
      }
      try {
        const picked =
          source === "files" ? await pickDocuments() : source === "photos" ? await pickPhotos(remaining) : await takePhoto();
        await addPicked(picked);
      } catch (err) {
        setAttachError(err instanceof PickerDenied ? err.message : MSG_PICKER_FAILED);
      }
    },
    [chips.length, addPicked],
  );

  const onRemoveChip = useCallback(
    (id: string) => {
      if (conversationId) attachmentUploads.remove(conversationId, id);
      dropMatchQuestion(id);
    },
    [conversationId, dropMatchQuestion],
  );
  const onRetryChip = useCallback(
    (id: string) => {
      if (conversationId) attachmentUploads.retry(conversationId, id);
    },
    [conversationId],
  );

  if (demo) {
    return (
      <View style={[styles.wrap, { borderTopColor: colours.border, backgroundColor: colours.canvas }]}>
        <View style={[styles.demo, { backgroundColor: colours.surface2, borderRadius: radius["2xl"] }]} testID="composer-demo">
          <AppText variant="sm" tone="secondary" align="center">
            {DEMO_COMPOSER_HINT}
          </AppText>
          {onStartNewChat ? <Button label={DEMO_COMPOSER_CTA} onPress={onStartNewChat} testID="composer-demo-cta" /> : null}
        </View>
        <Footer />
      </View>
    );
  }

  const trimmed = value.trim();
  const canSend =
    !running &&
    !busy &&
    !atParallelCap &&
    !gate.uploading &&
    !blockSend &&
    (trimmed.length > 0 || gate.sendable > 0 || sendableWithoutText) &&
    value.length <= MAX_MESSAGE_CHARS;
  const showCounter = value.length >= COUNTER_FROM;
  const addDisabled = running || busy;

  return (
    <View style={[styles.wrap, { borderTopColor: colours.border, backgroundColor: colours.canvas }]}>
      {atParallelCap ? (
        <AppText variant="xs" tone="muted" style={styles.note} testID="composer-parallel-note">
          {parallelCap !== 1 ? (
            "وصلت إلى الحدّ الأقصى للمحادثات المتزامنة — انتظر اكتمال إحداها."
          ) : iapEntryVisible ? (
            // web ChatInput parallel-cap note, «عرض الباقات» → the paywall
            <>
              محادثة أخرى قيد الإجابة — تتيح باقة «القصوى» حتى 5 محادثات متزامنة.{" "}
              <AppText
                variant="xs"
                weight={600}
                tone="link"
                accessibilityRole="link"
                onPress={() => openPaywall("parallel_limit")}
                testID="composer-parallel-plans"
              >
                عرض الباقات
              </AppText>
            </>
          ) : (
            "محادثة أخرى قيد الإجابة — انتظر اكتمالها ثم أرسل."
          )}
        </AppText>
      ) : null}

      {extraChips}
      {attachEnabled ? (
        <AttachmentChips chips={chips} onRemove={onRemoveChip} onRetry={onRetryChip} ocrPreviews={ocrPreviews} />
      ) : null}
      {attachError ? (
        <AppText variant="xs" tone="destructive" style={styles.note} testID="composer-attach-error">
          {attachError}
        </AppText>
      ) : null}

      <View style={[styles.box, { borderColor: colours.border, backgroundColor: colours.surface1, borderRadius: radius["2xl"] }]}>
        {attachEnabled ? (
          <Pressable
            testID="composer-add"
            accessibilityRole="button"
            accessibilityLabel="إضافة إلى الرسالة"
            accessibilityState={{ disabled: addDisabled }}
            disabled={addDisabled}
            hitSlop={6}
            onPress={() => setSheetOpen(true)}
            style={({ pressed }) => [styles.add, { opacity: addDisabled ? 0.4 : pressed ? 0.6 : 1 }]}
          >
            <Icon name="plus" size={22} colour={colours.textMuted} />
          </Pressable>
        ) : null}
        <TextInput
          ref={ref}
          testID="composer-input"
          value={value}
          onChangeText={onChangeText}
          onFocus={onFocus}
          onPressIn={onPressIn}
          onBlur={onBlur}
          multiline
          maxLength={MAX_MESSAGE_CHARS}
          placeholder="اكتب سؤالك القانوني…"
          placeholderTextColor={colours.textSubtle}
          accessibilityLabel="اكتب رسالتك"
          editable={!busy}
          textAlignVertical="top"
          style={[
            styles.input,
            typeVariants.base,
            { fontFamily: fontFamilyFor[400], color: colours.textPrimary },
          ]}
        />
        <View style={styles.side}>
          {running ? (
            <Pressable
              testID="composer-stop"
              accessibilityRole="button"
              accessibilityLabel="إيقاف"
              onPress={onStop}
              style={({ pressed }) => [styles.action, { backgroundColor: colours.textPrimary, opacity: pressed ? 0.7 : 1 }]}
            >
              <Icon name="stop" size={18} colour={colours.canvas} />
            </Pressable>
          ) : (
            <Pressable
              testID="composer-send"
              accessibilityRole="button"
              accessibilityLabel={gate.uploading || blockSend ? "جارٍ رفع المرفقات" : "إرسال"}
              accessibilityState={{ disabled: !canSend }}
              disabled={!canSend}
              onPress={() => {
                // Web: a send clears the line (a too-long text replaces it
                // with its own error, shown by the screen).
                setAttachError(null);
                // Sending never waits on the same-file popup: a pending one
                // counts as «رفع نسخة جديدة» (the manager closes every chip
                // this send takes to later answers).
                dismissMatchPopup();
                onSend();
              }}
              style={({ pressed }) => [
                styles.action,
                {
                  backgroundColor: canSend ? colours.primary : colours.surface3,
                  opacity: pressed ? 0.7 : 1,
                },
              ]}
            >
              <Icon name="send" size={18} colour={canSend ? colours.primaryFg : colours.textSubtle} />
            </Pressable>
          )}
        </View>
      </View>

      {showCounter ? (
        <AppText
          variant="xs"
          tone={value.length >= MAX_MESSAGE_CHARS ? "destructive" : "muted"}
          style={styles.counter}
          testID="composer-counter"
        >
          {`${LRI}${formatNumber(value.length)} / ${formatNumber(MAX_MESSAGE_CHARS)}${PDI}`}
        </AppText>
      ) : null}

      <Footer />

      {attachEnabled ? (
        <>
          <AttachSheet
            visible={sheetOpen}
            onClose={() => setSheetOpen(false)}
            onPick={(source) => void onPick(source)}
            canAttach={canAttach}
            libraryEnabled={filesEnabled}
            actions={attachActions}
          />
          {filesEnabled ? (
            <>
              <LibraryFileSheet
                visible={libraryOpen}
                onClose={() => setLibraryOpen(false)}
                onPick={(pick) => void onPickLibrary(pick)}
              />
              <FileMatchSheet
                key={matchKey}
                visible={matchVisible}
                items={matchQueue.items}
                onResolve={matchQueue.resolve}
              />
            </>
          ) : null}
        </>
      ) : null}
    </View>
  );
});

function Footer() {
  return (
    <AppText variant="xs" tone="subtle" align="center" style={styles.footer} testID="composer-ai-footer">
      {AI_FOOTER}
    </AppText>
  );
}

const styles = StyleSheet.create({
  wrap: { paddingHorizontal: 12, paddingTop: 8, borderTopWidth: StyleSheet.hairlineWidth },
  note: { marginBottom: 6, paddingHorizontal: 4 },
  box: { flexDirection: "row", alignItems: "flex-end", borderWidth: 1, paddingStart: 14, paddingEnd: 6, paddingVertical: 6 },
  add: { width: 36, height: 38, marginStart: -10, alignItems: "center", justifyContent: "center" },
  input: {
    flex: 1,
    minHeight: 40,
    maxHeight: 160,
    paddingTop: 8,
    paddingBottom: 8,
    textAlign: "right",
    writingDirection: "rtl",
  },
  side: { paddingBottom: 2, paddingStart: 6 },
  action: { width: 38, height: 38, borderRadius: 19, alignItems: "center", justifyContent: "center" },
  counter: { marginTop: 4, paddingHorizontal: 4 },
  footer: { paddingTop: 6, paddingBottom: 6 },
  demo: { padding: 14, gap: 10 },
});
