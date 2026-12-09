import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFocusEffect, useIsFocused } from "expo-router";
import { useCallback, useEffect, useMemo, useState } from "react";
import { BackHandler } from "react-native";
import { KeyboardController } from "react-native-keyboard-controller";
import { useStore } from "zustand";

import { pendingFollowUpQuestions, questionsForMessage, type Attachment, type FollowUpQuestion } from "@contracts";

import { listFollowUpQuestions, markFollowUpQuestionsPending } from "@/api/follow-up-questions";
import { chatEngine } from "@/chat/chat-engine";
import { followUpKeys } from "@/chat/keys";

import { applyFollowUpStatuses, type FollowUpOutcome } from "./model";
import { followUpStore } from "./runtime";
import type { FollowUpSheetState } from "./store";

// «أسئلة المتابعة» for one chat screen (plan search_assessor_threads.md §15):
// the conversation's open + pending questions (the line under each asking
// reply, the «الأسئلة المعلقة (n)» pill) and the sheet that asks them.
//
// The list is fetched when the conversation opens and refetched when a turn
// ends (the send engine invalidates it); live rows are merged in by the
// controller. The sheet slides up on its own only for a LIVE reply — opening a
// conversation never raises it: the line and the pill wait to be tapped.

const NO_QUESTIONS: FollowUpQuestion[] = [];

/** The files the answer message carries (document questions). */
export interface FollowUpSendFiles {
  optimisticAttachments: Attachment[];
  /** The server took the message: drop exactly these chips. */
  release: () => void;
}

export type FollowUpSendOutcome = Extract<FollowUpOutcome, { kind: "send" }>;

export interface FollowUps {
  /** Open + pending questions of the conversation. */
  questions: FollowUpQuestion[];
  /** «الأسئلة المعلقة (n)». */
  pendingCount: number;
  /** The sheet on screen now (null = none). */
  sheet: FollowUpSheetState | null;
  /** The line under a reply: that reply's open + pending questions. */
  openForMessage: (messageId: string) => void;
  /** The pill: every pending question. */
  openPending: () => void;
  /** ✕, Android back, or the user turning to something else. */
  close: () => void;
  /** The sheet's ONE message. */
  send: (outcome: FollowUpSendOutcome, files: FollowUpSendFiles) => void;
  /** «تخطي» without a message: these become pending. */
  park: (questionIds: string[]) => void;
}

export interface UseFollowUpsOptions {
  /** `null` = a new chat (nothing to ask yet). */
  conversationId: string | null;
  /** False on the shared demo conversation (it refuses sends). */
  enabled: boolean;
}

export function useFollowUps({ conversationId, enabled }: UseFollowUpsOptions): FollowUps {
  const qc = useQueryClient();
  const active = !!conversationId && enabled;

  const { data } = useQuery({
    queryKey: followUpKeys.list(conversationId ?? ""),
    queryFn: () => listFollowUpQuestions(conversationId as string),
    enabled: active,
    // A build ahead of the backend's route, or an outage: no questions, no
    // noise — the next turn asks again.
    retry: false,
  });
  const questions = (active ? data : undefined) ?? NO_QUESTIONS;
  const pendingCount = useMemo(() => pendingFollowUpQuestions(questions).length, [questions]);

  // A live sheet opens only on the chat that is on screen…
  useFocusEffect(
    useCallback(() => {
      if (!conversationId) return undefined;
      followUpStore.setVisible(conversationId);
      return () => followUpStore.clearVisible(conversationId);
    }, [conversationId]),
  );
  // …and never outlives the visit: leaving the conversation closes it.
  useEffect(() => {
    if (!conversationId) return undefined;
    return () => followUpStore.close(conversationId);
  }, [conversationId]);

  const wanted = useStore(followUpStore.api, (s) => (conversationId ? (s.sheets[conversationId] ?? null) : null));
  // The keyboard goes first, the sheet after it: the composer it covers must
  // not keep an invisible focus, and a commit right before a keyboard move can
  // cost the sticky bar its animation on iOS (keyboard-controller docs).
  const wantedSeq = wanted?.seq ?? null;
  const [presentedSeq, setPresentedSeq] = useState<number | null>(null);
  useEffect(() => {
    if (wantedSeq === null) return undefined;
    let cancelled = false;
    const present = () => {
      if (!cancelled) setPresentedSeq(wantedSeq);
    };
    const hidden = KeyboardController.isVisible() ? KeyboardController.dismiss() : Promise.resolve();
    void hidden.then(present, present);
    return () => {
      cancelled = true;
    };
  }, [wantedSeq]);
  const sheet = active && wanted !== null && presentedSeq === wanted.seq ? wanted : null;

  const close = useCallback(() => {
    if (conversationId) followUpStore.close(conversationId);
  }, [conversationId]);

  // Android back closes the sheet before it leaves the chat (as ✕ does).
  const focused = useIsFocused();
  const open = sheet !== null;
  useEffect(() => {
    if (!open || !focused) return undefined;
    const sub = BackHandler.addEventListener("hardwareBackPress", () => {
      close();
      return true;
    });
    return () => sub.remove();
  }, [open, focused, close]);

  // Read at tap time (not from this render): the callbacks stay stable for the
  // list's rows.
  const openForMessage = useCallback(
    (messageId: string) => {
      if (!conversationId || !enabled) return;
      const list = qc.getQueryData<FollowUpQuestion[]>(followUpKeys.list(conversationId)) ?? NO_QUESTIONS;
      followUpStore.open(conversationId, questionsForMessage(list, messageId), "line");
    },
    [conversationId, enabled, qc],
  );
  const openPending = useCallback(() => {
    if (!conversationId || !enabled) return;
    const list = qc.getQueryData<FollowUpQuestion[]>(followUpKeys.list(conversationId)) ?? NO_QUESTIONS;
    followUpStore.open(conversationId, pendingFollowUpQuestions(list), "pill");
  }, [conversationId, enabled, qc]);

  const send = useCallback(
    (outcome: FollowUpSendOutcome, files: FollowUpSendFiles) => {
      if (!conversationId) return;
      followUpStore.close(conversationId);
      // An ordinary send: the optimistic bubble, the stream, the retry. The
      // composer's own text and chips are not part of it. The list follows the
      // server from the engine (parked at `message_start`, refetched at the end).
      chatEngine
        .send({
          conversationId,
          content: outcome.content,
          attachmentIds: outcome.attachmentIds.length > 0 ? outcome.attachmentIds : undefined,
          optimisticAttachments: files.optimisticAttachments,
          followUp: { answers: outcome.answers, skippedIds: outcome.skippedIds },
          onCommitted: files.release,
        })
        .catch(() => undefined);
    },
    [conversationId],
  );

  const park = useCallback(
    (questionIds: string[]) => {
      if (!conversationId || questionIds.length === 0) return;
      const key = followUpKeys.list(conversationId);
      // Shown at once; the refetch settles it (a failed call puts them back as
      // open — nothing was lost, the line still offers them).
      qc.setQueryData<FollowUpQuestion[]>(key, (old) => applyFollowUpStatuses(old, { pending: questionIds }));
      markFollowUpQuestionsPending(conversationId, questionIds)
        .catch(() => undefined)
        .then(() => qc.invalidateQueries({ queryKey: key, exact: true }))
        .catch(() => undefined);
    },
    [conversationId, qc],
  );

  return useMemo(
    () => ({ questions, pendingCount, sheet, openForMessage, openPending, close, send, park }),
    [questions, pendingCount, sheet, openForMessage, openPending, close, send, park],
  );
}
