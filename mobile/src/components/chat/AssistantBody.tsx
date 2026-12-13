import { memo, useCallback, useMemo, useState } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import {
  parseExtendedPlan,
  parseNextSteps,
  parseQuoteRefs,
  parseTemplatesUsed,
  questionsForMessage,
  type Message,
  type QuoteRef,
} from "@contracts";

import { useDeepSearchSummary, useIsConversationRunning, useReferencedItems } from "@/chat/stream-store";
import { citationTarget } from "@/chat/use-workspace-lookup";
import { ActionSheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { copyActions, CopyMenu } from "@/components/CopyMenu";
import { IconButton } from "@/components/IconButton";
import { Markdown } from "@/components/markdown/Markdown";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";
import { typeVariants } from "@/theme/typography";

import { AgentQuestion } from "./AgentQuestion";
import {
  answerCopyText,
  citationLabel,
  citationPress,
  citationPressableAt,
  citationsPressable,
  ocrNoticeLines,
  referencedIdsOf,
} from "./answer-extras";
import { useChatRow } from "./ChatContext";
import { DeepSearchSummaryChip } from "./DeepSearchProgress";
import { RetryButton } from "./FailedBubble";
import { FollowUpLine } from "./follow-up/FollowUpLine";
import { NextStepChips } from "./NextStepChips";
import { OpenArtifactButton } from "./OpenArtifactButton";
import { PlanCard } from "./PlanCard";
import { QuoteRefSheet } from "./QuoteRefSheet";
import { sourceButtonIds } from "./sources-model";
import { TemplatesUsedLine } from "./TemplatesUsedLine";

// M4 — an assistant answer: unframed full-width markdown (port of the web's
// MessageBubble assistant branch). Settled extras: «القوالب المستخدمة»,
// next-step chips (latest answer only), نسخ + «إعادة التوليد». An
// `agent_question` turn renders as the framed «السؤال» callout instead — or,
// paused with `pause_reason = "extended_plan"`, as the «بحث شامل» plan card in
// the same frame (a malformed card falls back to the row's text).
// «افتح ال…» reopens the turn's agent output over the chat — and, like the
// web, the earlier outputs the reply leans on (`referenced_item_ids`); outputs
// only, «البحث الشامل» first, plus the files they cite (OpenArtifactButton).
// OCR page-budget notices (`metadata.ocr_notices`) sit above the answer that
// rests on them. A reply built from a prior report (`metadata.quote_refs`):
// its `[n]` open the quote itself (QuoteRefSheet), and نسخ appends the quotes.
// A reply whose «أسئلة المتابعة» are still open or pending carries the line
// that reopens them in the sheet (FollowUpLine) — on any reply, not only the
// latest one.

const NO_QUOTES: QuoteRef[] = [];

export interface AssistantBodyProps {
  message: Message;
  /** Live text while this row streams (null = settled). */
  streamingContent?: string | null;
  /** The newest row of the conversation (next-step chips). */
  isLatest?: boolean;
}

export const AssistantBody = memo(function AssistantBody({ message, streamingContent = null, isLatest = false }: AssistantBodyProps) {
  const { colours } = useTheme();
  const {
    conversationId,
    isDemo,
    artifactKinds,
    artifactInfo,
    pasteIntoComposer,
    regenerate,
    openCitation,
    openArtifact,
    choosePlan,
    followUpQuestions,
    openFollowUps,
  } = useChatRow();
  const running = useIsConversationRunning(conversationId);
  const summary = useDeepSearchSummary(message.message_id);
  const liveReferenced = useReferencedItems(message.message_id);
  const [menu, setMenu] = useState(false);

  const streaming = streamingContent !== null;
  const content = streaming ? streamingContent : message.content;
  const settled = !streaming && !message.isOptimistic;
  const isQuestion = message.metadata?.kind === "agent_question";
  // Memoized on the raw value so the card keeps its props while another row streams.
  const rawPlan =
    isQuestion && message.metadata?.pause_reason === "extended_plan" ? message.metadata?.extended_plan : undefined;
  const planCard = useMemo(() => (rawPlan === undefined ? null : parseExtendedPlan(rawPlan)), [rawPlan]);
  // Persisted with the reply (they arrive with the refetch at done); never on
  // the agent_question callout. Memoized on the raw values.
  const rawQuoteRefs = isQuestion ? undefined : message.metadata?.quote_refs;
  const quoteRefs = useMemo(() => parseQuoteRefs(rawQuoteRefs), [rawQuoteRefs]);
  const rawOcrNotices = isQuestion ? undefined : message.metadata?.ocr_notices;
  const ocrNotices = useMemo(() => ocrNoticeLines(rawOcrNotices), [rawOcrNotices]);
  const [openQuote, setOpenQuote] = useState<QuoteRef | null>(null);

  // Copy reads at tap time: the live stream while it arrives (Y2); settled,
  // with the quotes its [n] open.
  const getText = useCallback(() => answerCopyText(content ?? "", streaming, quoteRefs), [content, streaming, quoteRefs]);

  // K2 — `[n]` opens the agent_search artifact's reference n; a prior-report
  // reply's quotes win over it (web `renderCitation`). Inert while streaming.
  const target = isQuestion || streaming ? null : citationTarget(message, artifactKinds);
  const quotes = streaming ? NO_QUOTES : quoteRefs;
  const onCitationPress = useMemo(() => {
    if (!citationsPressable(quotes, target)) return undefined;
    return (n: number) => {
      const press = citationPress(n, quotes, target);
      if (press?.kind === "quote") setOpenQuote(press.quote);
      else if (press?.kind === "source") openCitation(press.target, n);
      else if (press?.kind === "report") openArtifact(press.target);
    };
  }, [quotes, target, openCitation, openArtifact]);
  // A prior-report reply: a number with no quote behind it is the plain, muted
  // marker, and the quote markers say «عرض المرجع رقم n» (web QuoteRefMarker).
  const isCitationPressable = useMemo(
    () => (quotes.length > 0 ? (n: number) => citationPressableAt(n, quotes, target) : undefined),
    [quotes, target],
  );
  const labelCitation = useMemo(() => (quotes.length > 0 ? (n: number) => citationLabel(n, quotes) : undefined), [quotes]);

  const templates = useMemo(
    () => (settled && !isQuestion && !message.isFailed ? parseTemplatesUsed(message.metadata?.templates_used) : undefined),
    [settled, isQuestion, message.isFailed, message.metadata?.templates_used],
  );
  const nextSteps = useMemo(
    () => (isLatest && settled && !isQuestion && !message.isFailed && !isDemo ? parseNextSteps(message.metadata?.next_steps) : []),
    [isLatest, settled, isQuestion, message.isFailed, isDemo, message.metadata?.next_steps],
  );

  const hasFollowUps = useMemo(
    () =>
      settled && !isQuestion && !message.isFailed && !isDemo
        ? questionsForMessage(followUpQuestions, message.message_id).length > 0
        : false,
    [settled, isQuestion, message.isFailed, isDemo, followUpQuestions, message.message_id],
  );

  // The button's cards: outputs only — «البحث الشامل» first, then the turn's
  // own, then the earlier ones the reply leans on; none while the
  // conversation's cards are still loading (`artifactInfo` null). `[n]` above
  // keeps the turn's own, unfiltered ids (`citationTarget`).
  const referencedIds = referencedIdsOf(message.referenced_item_ids, liveReferenced);
  const openable = useMemo(
    () =>
      settled && !isQuestion && !message.isFailed
        ? sourceButtonIds(message.artifact_ids, referencedIds, artifactInfo)
        : [],
    [settled, isQuestion, message.isFailed, message.artifact_ids, referencedIds, artifactInfo],
  );

  const body = (
    <Markdown
      content={content ?? ""}
      streaming={streaming}
      variant="chat"
      onCitationPress={onCitationPress}
      isCitationPressable={isCitationPressable}
      citationLabel={labelCitation}
    />
  );
  const notices = ocrNotices.length > 0 ? <OcrNotices lines={ocrNotices} /> : null;

  return (
    <View style={[styles.wrap, isQuestion && styles.tight]} testID={streaming ? "assistant-message-streaming" : "assistant-message"}>
      {summary ? <DeepSearchSummaryChip summary={summary} /> : null}
      <AppText variant="xs" tone="muted" style={styles.caption}>
        ريحان
      </AppText>

      {/* A plan card's buttons must stay separately reachable by VoiceOver /
          TalkBack — an accessible wrapper would fold them into one element. */}
      <Pressable
        onLongPress={() => setMenu(true)}
        delayLongPress={350}
        accessible={planCard === null}
        accessibilityHint="اضغط مطولاً لخيارات النسخ"
      >
        {isQuestion && planCard ? (
          <AgentQuestion suggestions={undefined} header={false}>
            <PlanCard
              key={planCard.run_id}
              card={planCard}
              conversationId={conversationId}
              isLatest={isLatest}
              // The demo conversation refuses sends — its card stays read-only.
              onChoose={isDemo ? undefined : choosePlan}
            />
          </AgentQuestion>
        ) : isQuestion ? (
          <AgentQuestion suggestions={message.metadata?.suggestions}>{body}</AgentQuestion>
        ) : message.isFailed ? (
          <View style={[styles.failedFrame, { borderColor: colours.destructive }]}>
            {notices}
            {body}
          </View>
        ) : (
          <>
            {notices}
            {body}
          </>
        )}
      </Pressable>

      {openable.length > 0 && artifactInfo ? (
        <OpenArtifactButton
          messageId={message.message_id}
          conversationId={conversationId}
          ids={openable}
          info={artifactInfo}
          onOpen={openArtifact}
        />
      ) : null}
      {templates !== undefined ? <TemplatesUsedLine templates={templates} /> : null}
      {hasFollowUps ? <FollowUpLine disabled={running} onPress={() => openFollowUps(message.message_id)} /> : null}
      {nextSteps.length > 0 ? <NextStepChips steps={nextSteps} onPaste={pasteIntoComposer} /> : null}

      {message.isFailed && !running && !isDemo ? (
        <View style={styles.failedRow}>
          <AppText variant="xs" tone="destructive">
            فشل إرسال الرسالة
          </AppText>
          <RetryButton onPress={() => regenerate(message.message_id)} />
        </View>
      ) : null}

      {settled && !message.isFailed ? (
        <View style={styles.actions}>
          <CopyMenu getText={getText} testID="assistant-message-copy" />
          {!isDemo && !running ? (
            <IconButton
              icon="regenerate"
              label="إعادة التوليد"
              size={18}
              colour={colours.textMuted}
              onPress={() => regenerate(message.message_id)}
              testID="assistant-message-regenerate"
            />
          ) : null}
        </View>
      ) : null}

      <ActionSheet visible={menu} onClose={() => setMenu(false)} actions={copyActions(getText)} testID="assistant-message-menu" />
      {quoteRefs.length > 0 ? <QuoteRefSheet quote={openQuote} onClose={() => setOpenQuote(null)} /> : null}
    </View>
  );
});

/** Which pages of the turn's files were extracted (web MessageBubble
 *  `ocr_page_budget` note): one line each, in the warning family. */
function OcrNotices({ lines }: { lines: string[] }) {
  const { colours, radius } = useTheme();
  return (
    <View
      testID="ocr-notices"
      style={[
        styles.notices,
        { backgroundColor: colours.warningBg, borderColor: withAlpha(colours.warningFg, 0.25), borderRadius: radius.md },
      ]}
    >
      {lines.map((line, i) => (
        <AppText key={i} variant="xs" style={[styles.noticeLine, { color: colours.warningFg }]}>
          {line}
        </AppText>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  notices: { borderWidth: 1, paddingHorizontal: 12, paddingVertical: 8, marginBottom: 10 },
  // Web `leading-relaxed`.
  noticeLine: { lineHeight: Math.round(typeVariants.xs.fontSize * 1.625) },
  wrap: { alignSelf: "stretch", marginBottom: 28 },
  tight: { marginBottom: 12 },
  caption: { marginBottom: 4 },
  failedFrame: { borderWidth: 2, borderRadius: 16, paddingHorizontal: 14, paddingVertical: 12 },
  failedRow: { flexDirection: "row", alignItems: "center", gap: 8, marginTop: 8 },
  // minHeight 44 = the copy button's slop-extended target fits even without
  // the (44dp) regenerate button (demo / running).
  actions: { flexDirection: "row", alignItems: "center", gap: 2, marginTop: 4, minHeight: 44 },
});
