"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useParams } from "next/navigation";
import { useAuthStore } from "@/stores/auth-store";
import { useChatStore } from "@/stores/chat-store";
import { useOnboardingStore } from "@/stores/onboarding-store";
import { usePreferencesStore } from "@/stores/preferences-store";
import { useTourStore } from "@/stores/tour-store";
import { useIntroOfferStore } from "@/stores/intro-offer-store";
import { useIsMobile } from "@/hooks/use-media-query";
import { useDemoKey } from "@/hooks/use-demo-conversation";
import { useConversationWorkspace } from "@/hooks/use-workspace";
import {
  clickTourAnchor,
  dismissSourceDialog,
  isFileRefDialogOpen,
  queryTourAnchor,
  useTourAnchor,
  useTourDomBeats,
} from "@/hooks/use-tour-anchor";
import { TourCard } from "./TourCard";
import { TourSpotlight } from "./TourSpotlight";
import {
  TOUR_ARIA_LABEL,
  TOUR_MISSING_ANCHOR_MS,
  TOUR_READY_ANCHOR,
  TOUR_SCRIPTS,
  TOUR_STALL_MS,
  stallAdvances,
  type TourAnchorId,
  type TourCondition,
  type TourEnterAction,
} from "./tour-content";
import { tourAttachmentItemId, tourMergedItemId } from "./tour-targets";
import { escapeEndsTour } from "./tour-logic";

// ---------------------------------------------------------------------------
// Soft bridge to `preferences-store`
//
// The `tour_workspace_seen` flag (plan §4.3) lives on a store this file does
// not own, so it is written structurally rather than through a typed selector,
// which would hard-couple the two files.
//
// It is WRITTEN ONLY — nothing reads it back. The tour re-runs on every entry
// to «محادثة تجريبية» (see `useTourAutoStart`), so there is no seen-gate left to
// read. The write is kept because it records whether a user ever completed the
// tour, and because restoring the once-per-account behaviour is then a
// one-condition change rather than a re-plumb. Only the original script writes
// it — the flag is named for «جولة المخرجات», and the «البحث الشامل» tour has
// no seen-flag of its own (nothing would read one).
// ---------------------------------------------------------------------------

/** Candidate action names, in preference order — whichever exists is called. */
const TOUR_SEEN_ACTIONS = ["markTourWorkspaceSeen", "markTourSeen"] as const;

function markTourSeen(): void {
  const state = usePreferencesStore.getState() as unknown as Record<string, unknown>;
  for (const name of TOUR_SEEN_ACTIONS) {
    const action = state[name];
    if (typeof action === "function") {
      void (action as () => unknown)();
      return;
    }
  }
}

// ---------------------------------------------------------------------------

const NO_ANCHORS: readonly TourAnchorId[] = [];

/** How many times the auto-start retries while waiting for Act 1's anchor. */
const AUTO_START_ATTEMPTS = 14;
const AUTO_START_INTERVAL_MS = 700;

/**
 * Grace between dismissing the reveal dialog and closing the workspace pane
 * underneath it (`onEnter: "return-to-chat"`). Comfortably longer than the
 * Radix close animation, short enough that the last step's anchor is found well
 * inside the missing-anchor fuse.
 */
const DIALOG_SETTLE_MS = 220;

interface BeatSnapshot {
  openItemId: string | null;
  focusedReferenceN: number | null;
  paneOpen: boolean;
  sourceDialogOpen: boolean;
  crossrefsExpanded: boolean;
  fileRefDialogOpen: boolean;
  /** Seen open during this step, closed again (see `fileRefSeenFor`). */
  fileRefDialogDismissed: boolean;
}

function isSatisfied(condition: TourCondition, snapshot: BeatSnapshot): boolean {
  if (condition.kind === "store") {
    switch (condition.beat) {
      case "wi-open":
        return snapshot.openItemId !== null;
      case "wi-closed":
        return snapshot.openItemId === null;
      // [6] after migration 128 renumbered the fixture — see the DATA COUPLING
      // note in tour-content.ts. The number lives in both files and must move
      // in lockstep; 128's verification block is what catches a mismatch.
      case "reference-6":
        return snapshot.focusedReferenceN === 6;
      case "pane-closed":
        return !snapshot.paneOpen;
    }
  }
  switch (condition.beat) {
    case "source-dialog-open":
      return snapshot.sourceDialogOpen;
    case "crossrefs-expanded":
      return snapshot.crossrefsExpanded;
    case "file-ref-dialog-open":
      return snapshot.fileRefDialogOpen;
    case "file-ref-dialog-dismissed":
      return snapshot.fileRefDialogDismissed;
  }
}

// ---------------------------------------------------------------------------
// «البحث الشامل» navigation (`onEnter`)
// ---------------------------------------------------------------------------

/** Which derived item an action needs before it can run. */
function enterActionTarget(action: TourEnterAction): "attachment" | "merged" | null {
  switch (action) {
    case "open-attachment":
      return "attachment";
    case "open-merged":
    case "focus-file-chip":
      return "merged";
    default:
      return null;
  }
}

interface PaneActionContext {
  conversationId: string;
  attachmentId: string | null;
  mergedId: string | null;
  isMobile: boolean;
}

/**
 * The pane moves of the «البحث الشامل» script — the chat store's own public
 * actions (the same ones a click on a card or a header button calls), plus the
 * one pane view that has no store state («الخيوط»), which goes through
 * `tour-store`'s pane request.
 */
function performPaneAction(action: TourEnterAction, ctx: PaneActionContext): void {
  const chat = useChatStore.getState();
  const { conversationId, attachmentId, mergedId, isMobile } = ctx;
  switch (action) {
    case "open-attachment":
      if (attachmentId) chat.openWorkspaceItem(conversationId, attachmentId);
      return;
    case "show-threads": {
      // List mode of an OPEN pane: open it if the user closed it, then leave
      // whatever item is open. The tab and the «الخيوط» switch follow the
      // request (WorkspacePane / PaneFilesTab).
      if (!chat.workspaceByConversation[conversationId]?.isOpen) {
        chat.toggleWorkspace(conversationId);
      }
      useChatStore.getState().closeWorkspaceItem(conversationId);
      useTourStore.getState().requestPaneThreads(conversationId);
      return;
    }
    case "show-plan-card":
      // The card is in the chat. Below `md` the pane is a full-viewport
      // overlay over it; on desktop only full page hides it.
      if (isMobile) chat.closeWorkspace(conversationId);
      else chat.setWorkspaceExpanded(conversationId, false);
      return;
    case "open-merged":
      if (mergedId) chat.openWorkspaceItem(conversationId, mergedId);
      return;
    case "focus-file-chip": {
      // Step 4 left it open — unless the user moved on (a child report, the
      // list, the X). Only then is there anything to redo.
      const ws = chat.workspaceByConversation[conversationId];
      if (mergedId && (!ws?.isOpen || ws.openItemId !== mergedId)) {
        chat.openWorkspaceItem(conversationId, mergedId);
      }
      return;
    }
    default:
      return;
  }
}

/**
 * Run `fn` once no Radix dialog is in the way — the same rule as
 * `return-to-chat`, for every pane move: a modal dialog owns the body scroll
 * lock, and yanking its parent out of the tree mid-close strands
 * `pointer-events: none` on <body>. No dialog open ⇒ run now; one open ⇒
 * dismiss it, wait `DIALOG_SETTLE_MS`, then run. Returns the cancel.
 */
function afterDialogSettles(fn: () => void): () => void {
  if (!dismissSourceDialog()) {
    fn();
    return () => {};
  }
  const timerId = window.setTimeout(fn, DIALOG_SETTLE_MS);
  return () => window.clearTimeout(timerId);
}

/**
 * Entry trigger: the tour runs EVERY time «محادثة تجريبية» is opened, not once
 * per account (owner decision 2026-08-11). That conversation exists only to be
 * toured, so arriving there IS the request to see it — and a user who wants to
 * re-watch shouldn't have to hunt through the settings popover for it.
 *
 * Fires when: authenticated · preferences hydrated · the profession dialog is
 * NOT on screen and has nothing left to ask (never both at once) · «عرض الشهر
 * الأول» is neither open nor about to open · this is the demo
 * conversation · and Act 1's anchor has actually rendered. The last two are
 * separate tests on purpose: the first says the script matches this screen, the
 * second says the screen has finished painting it.
 *
 * THE MODAL THIS CHAINS BEHIND CHANGED (edu_series.md §8, A1). Signup used to
 * open the full 4-step «اتعرف على ريحان»; it now opens the profession step
 * ALONE. `onboardingOpen` is a live "a dialog is on screen" gate rather than a
 * seen-flag, so it re-points itself for free — the profession dialog holds it
 * and its dismissal releases it. But it is read through a render-time selector,
 * and `OnboardingDialog` is mounted BEFORE this component in `ChatLayoutClient`,
 * so its open() lands during the same passive-effect flush that runs the effect
 * below — which would still see a stale `false` and start the tour underneath
 * the modal about to paint.
 *
 * `professionPending` closes that hole, because the dismissal itself is what
 * writes the column: exactly `null` means the question is unanswered, i.e. the
 * profession step is open or about to be. `saveProfession` is optimistic, so it
 * flips non-null («declined» included) the instant the user dismisses — exactly
 * when the tour should take over. `undefined` is a degraded/unknown read and is
 * NOT treated as pending: the dialog never prompts on `undefined` either, so
 * there would be nothing to wait for.
 *
 * RE-ARMING IS KEYED ON THE CONVERSATION, NOT ON A BOOLEAN. `startedForRef`
 * holds the conversation the tour was last auto-started for, so:
 *   - skip/finish while STAYING on the demo → stays closed (the ref still
 *     matches, so no effect re-run can reopen it). Dismissal must mean dismissed.
 *   - navigate away and come back → the ref no longer matches, so it runs again.
 * A plain boolean could only do one of those two.
 *
 * `tour_workspace_seen` is deliberately NOT consulted here any more. It is still
 * written on finish/skip — it costs nothing, records whether a user has ever
 * completed the tour, and keeps this decision one line from being reverted.
 * Any other entry point just calls `useTourStore.getState().open(key)` with
 * the current conversation's demo key (there is none today: the sidebar
 * re-entry was removed on 2026-08-16).
 *
 * TWO DEMOS, TWO SCRIPTS (shamil_demo_tour.md). Everything above applies to
 * both; the conversation's `demo_key` picks the script (`TOUR_SCRIPTS`) and
 * the anchor that says its chat has painted (`TOUR_READY_ANCHOR` — the
 * original's first anchor, the «البحث الشامل» plan card). Moving from one demo
 * to the other re-arms (different conversation id), and `TourRunner` closes a
 * script that finds itself on the other demo.
 */
function useTourAutoStart(isOpen: boolean, conversationId?: string): void {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const isHydrated = usePreferencesStore((s) => s.isHydrated);
  const onboardingOpen = useOnboardingStore((s) => s.isOpen);
  // Exactly null = the profession question is still owed. A stored «declined»
  // with the one re-ask not yet done is owed too (profession_intro_offer §4.8)
  // — same stale-selector hole as the null case below.
  const professionPending = useAuthStore((s) => s.user?.profession_group === null);
  const reaskPending = useAuthStore((s) => s.user?.profession_group === "declined");
  const reaskDone = usePreferencesStore((s) => s.professionReaskDone);
  // «عرض الشهر الأول» — open, or about to open after a profession save. The
  // tour's root sits above every Radix layer and would bury it.
  const introOfferHold = useIntroOfferStore((s) => s.isOpen || s.checking);
  // Null = not a demo (or the detail is still loading); otherwise WHICH demo.
  const demoKey = useDemoKey(conversationId);
  const startedForRef = useRef<string | null>(null);

  useEffect(() => {
    // Left the demo (or landed on an ordinary chat): forget the last run so
    // coming back re-arms. Done here rather than in a cleanup so a re-render
    // that merely toggles `isOpen` cannot clear it.
    if (!demoKey || !conversationId) {
      startedForRef.current = null;
      return;
    }
    if (isOpen || startedForRef.current === conversationId) return;
    if (
      !isAuthenticated ||
      !isHydrated ||
      onboardingOpen ||
      professionPending ||
      (reaskPending && !reaskDone) ||
      introOfferHold
    ) {
      return;
    }

    const readyAnchor = TOUR_READY_ANCHOR[demoKey];
    const tryStart = (): boolean => {
      if (startedForRef.current === conversationId) return true;
      if (queryTourAnchor(readyAnchor) === null) return false;
      startedForRef.current = conversationId;
      useTourStore.getState().open(demoKey);
      return true;
    };

    if (tryStart()) return;

    let attempts = 0;
    const intervalId = window.setInterval(() => {
      attempts += 1;
      if (tryStart() || attempts >= AUTO_START_ATTEMPTS) {
        window.clearInterval(intervalId);
      }
    }, AUTO_START_INTERVAL_MS);
    return () => window.clearInterval(intervalId);
  }, [
    isOpen,
    isAuthenticated,
    isHydrated,
    onboardingOpen,
    professionPending,
    reaskPending,
    reaskDone,
    introOfferHold,
    demoKey,
    conversationId,
  ]);
}

/**
 * «جولة المخرجات» — the coach-mark tour over the real UI (plan §5).
 *
 * Self-gating and prop-less: mount it once beside `<OnboardingDialog />` in
 * `ChatLayoutClient` and it renders nothing until `tour-store` opens it.
 *
 * Layering: the whole tour portals to `document.body` at `z-[80]` — above the
 * mobile workspace overlay (`z-[60]`) and above portalled Radix layers
 * (`z-[70]`), because Act 3 has to point at things inside the «عرض المصدر»
 * dialog. The root is `pointer-events-none` and only `TourCard` re-enables
 * pointer events, so the app underneath stays fully usable and the tour can
 * never swallow the click it is asking for.
 */
export function TourOverlay() {
  const isOpen = useTourStore((s) => s.isOpen);
  const params = useParams();
  const rawId = params?.id;
  useTourAutoStart(isOpen, typeof rawId === "string" ? rawId : undefined);
  if (!isOpen) return null;
  return <TourRunner />;
}

/**
 * Interop alias only — `TourOverlay` (named) is the canonical export and
 * matches every other component in this codebase. Kept so a `import
 * TourOverlay from "@/components/tour/TourOverlay"` in the mounting file also
 * resolves.
 */
export default TourOverlay;

/**
 * The engine. Mounted only while the tour is open, so none of its observers,
 * rAF loops or listeners exist for the 99.9% of the session that is not a
 * tour.
 */
function TourRunner() {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  const params = useParams();
  const rawId = params?.id;
  const conversationId = typeof rawId === "string" ? rawId : undefined;

  // The script the tour was opened with (the demo's `demo_key`).
  const scriptKey = useTourStore((s) => s.scriptKey);
  const steps = TOUR_SCRIPTS[scriptKey];
  const stepCount = steps.length;
  const stepIndex = useTourStore((s) => s.stepIndex);
  const step = stepIndex < stepCount ? steps[stepIndex] : undefined;
  const isMobile = useIsMobile();
  const rootRef = useRef<HTMLDivElement | null>(null);

  // A script never runs on the OTHER demo: moving from one demo to the other
  // mid-tour closes it (not "seen" — it was not finished), and the auto-start
  // re-arms on the new conversation with its own script. An ordinary
  // conversation (null) is left as it always was.
  const demoKey = useDemoKey(conversationId);
  useEffect(() => {
    if (demoKey !== null && demoKey !== scriptKey) {
      useTourStore.getState().close();
    }
  }, [demoKey, scriptKey]);

  // «البحث الشامل»: the items its steps open, derived from the workspace list
  // the chat already holds (MessageList reads the same query). Not asked at
  // all for the original script.
  const { data: workspace } = useConversationWorkspace(
    scriptKey === "shamil" ? conversationId : undefined,
  );
  const attachmentId = useMemo(() => tourAttachmentItemId(workspace?.items), [workspace?.items]);
  const mergedId = useMemo(() => tourMergedItemId(workspace?.items), [workspace?.items]);

  // --- the four store beats (§5.3) -----------------------------------------
  // Read through selectors rather than DOM listeners: the click we care about
  // re-renders the very node that would carry the listener.
  const openItemId = useChatStore((s) =>
    conversationId
      ? s.workspaceByConversation[conversationId]?.openItemId ?? null
      : null,
  );
  const focusedReferenceN = useChatStore((s) =>
    conversationId
      ? s.workspaceByConversation[conversationId]?.focusedReferenceN ?? null
      : null,
  );
  const paneOpen = useChatStore((s) =>
    conversationId
      ? s.workspaceByConversation[conversationId]?.isOpen ?? false
      : false,
  );

  const finish = useCallback(() => {
    useTourStore.getState().close();
    // `tour_workspace_seen` is «جولة المخرجات»'s flag (see the bridge above).
    if (scriptKey === "workspace") markTourSeen();
  }, [scriptKey]);

  // Deterministic start state. Step 1 asks the user to open the WI; if the
  // pane were already open, that step's beat would be satisfied on arrival and
  // the tour would fast-forward past its own instruction. Runs once, on open.
  const didResetRef = useRef(false);
  useEffect(() => {
    if (didResetRef.current || !conversationId) return;
    didResetRef.current = true;
    useChatStore.getState().closeWorkspace(conversationId);
  }, [conversationId]);

  // Below `md` the chat is fully covered by the workspace overlay (§7.1), so
  // Act 1's anchors still measure to real — but invisible — rects. Refuse to
  // measure them; the card falls back to a centred panel.
  const anchorsUsable = step
    ? !(isMobile && paneOpen && step.stage === "chat")
    : false;
  const { rect, found, settled } = useTourAnchor(step?.anchors ?? NO_ANCHORS, {
    active: anchorsUsable,
    scrollBlock: step?.scrollBlock,
  });

  const needsDomBeats =
    (step?.advanceWhen?.some((condition) => condition.kind === "dom") ?? false) ||
    step?.hideWhile !== undefined;
  const beats = useTourDomBeats(needsDomBeats);

  // «البحث الشامل» step 5 ends on the popup's CLOSE, so the engine has to
  // remember that it was open: the key of the step during which it was seen
  // open. Keyed by step, so every step starts unseen with no reset to race.
  const stepKey = step?.key ?? null;
  const [fileRefSeenFor, setFileRefSeenFor] = useState<string | null>(null);
  useEffect(() => {
    if (stepKey !== null && beats.fileRefDialogOpen) setFileRefSeenFor(stepKey);
  }, [stepKey, beats.fileRefDialogOpen]);
  const fileRefDialogDismissed =
    stepKey !== null && fileRefSeenFor === stepKey && !beats.fileRefDialogOpen;

  // Step side effects. Act 3 ends inside the reveal dialog, inside an open WI,
  // inside the workspace pane — and the last step points at the composer, which
  // is behind all three. So it peels them off itself. Done here rather than as
  // steps the user clicks through: navigating BACK is not worth teaching.
  useEffect(() => {
    if (!step?.onEnter) return;
    if (step.onEnter === "close-source-dialog") {
      dismissSourceDialog();
      return;
    }
    // The «البحث الشامل» pane moves have their own effect below.
    if (step.onEnter !== "return-to-chat") return;
    // "return-to-chat": dialog FIRST, then the pane — and never in the same
    // tick. The reveal dialog is a modal Radix layer that owns the body scroll
    // lock; unmounting it by yanking its parent out mid-close is the classic
    // way to strand `pointer-events: none` on <body> and freeze the app. One
    // dismissal + one settle beat, then the workspace.
    dismissSourceDialog();
    const timerId = window.setTimeout(() => {
      // `closeWorkspace`, not `closeWorkspaceItem`: the last step points at the
      // composer, and below `md` the pane is a full-viewport overlay — closing
      // only the open item would leave the item LIST covering the anchor.
      if (conversationId) {
        useChatStore.getState().closeWorkspace(conversationId);
      }
    }, DIALOG_SETTLE_MS);
    return () => window.clearTimeout(timerId);
  }, [step, conversationId]);

  // «البحث الشامل» pane moves (`performPaneAction`). Once per step, as soon as
  // the item it needs is in the workspace list — `targetReady` flips false →
  // true once, so a list still loading on entry delays the move instead of
  // dropping it. The ids and the layout are read at run time from a ref, so a
  // refetch or a resize never re-fires a move. A dialog in the way is closed
  // first, with the settle gap (`afterDialogSettles`).
  const liveTargets = useRef<Omit<PaneActionContext, "conversationId">>({
    attachmentId,
    mergedId,
    isMobile,
  });
  useEffect(() => {
    liveTargets.current = { attachmentId, mergedId, isMobile };
  });
  const paneAction =
    step?.onEnter && step.onEnter !== "close-source-dialog" && step.onEnter !== "return-to-chat"
      ? step.onEnter
      : null;
  const paneTarget = paneAction ? enterActionTarget(paneAction) : null;
  const targetReady =
    paneTarget === null ||
    (paneTarget === "attachment" ? attachmentId !== null : mergedId !== null);
  useEffect(() => {
    if (!paneAction || !conversationId || !targetReady) return;
    // Step 5 arriving with the file-ref popup already open (a chip pressed
    // during step 4): a chip has been pressed, so leave it — the step waits
    // for the user to close it. Dismissing it here would read as "seen and
    // closed" and skip the step before its popup was read.
    if (paneAction === "focus-file-chip" && isFileRefDialogOpen()) return;
    return afterDialogSettles(() =>
      performPaneAction(paneAction, { conversationId, ...liveTargets.current }),
    );
  }, [step, paneAction, conversationId, targetReady]);

  // The «الخيوط» request stands for its step only.
  useEffect(() => {
    if (paneAction !== "show-threads") return;
    return () => useTourStore.getState().clearPaneRequest();
  }, [step, paneAction]);

  // --- advance --------------------------------------------------------------
  const snapshot: BeatSnapshot = {
    openItemId,
    focusedReferenceN,
    paneOpen,
    sourceDialogOpen: beats.sourceDialogOpen,
    crossrefsExpanded: beats.crossrefsExpanded,
    fileRefDialogOpen: beats.fileRefDialogOpen,
    fileRefDialogDismissed,
  };
  const satisfied =
    step?.advanceWhen?.some((condition) => isSatisfied(condition, snapshot)) ?? false;

  // `hideWhile`: the step's click opened a dialog over its own anchor (step 5's
  // popup over the chip). Paint nothing until it closes — the dim panels around
  // the chip would cover the popup's text, and the card sits above every Radix
  // layer. Chosen over moving the card aside: nothing to place, and the root is
  // pointer-events-none, so the popup's X / Esc / outside click all still work
  // (Esc belongs to the open dialog — see the keydown handler below).
  // Still hidden on the frame the popup closes: the step is satisfied and
  // advances in the effect below, so repainting its card would be a flicker.
  const hidden =
    step?.hideWhile !== undefined &&
    (satisfied || isSatisfied({ kind: "dom", beat: step.hideWhile }, snapshot));

  useEffect(() => {
    if (!step || !satisfied) return;
    useTourStore.getState().next(stepIndex);
  }, [step, satisfied, stepIndex]);

  // Nothing left to show (the script grew shorter, or the last «التالي» ran).
  useEffect(() => {
    if (!step) finish();
  }, [step, finish]);

  // --- stall guard (§5.3) ---------------------------------------------------
  const isClickStep = (step?.advanceWhen?.length ?? 0) > 0;
  const [showNext, setShowNext] = useState(!isClickStep);

  useEffect(() => {
    if (!step) return;
    const clickStep = (step.advanceWhen?.length ?? 0) > 0;
    setShowNext(!clickStep);
    if (!clickStep) return;
    const timerId = window.setTimeout(() => setShowNext(true), TOUR_STALL_MS);
    return () => window.clearTimeout(timerId);
  }, [step]);

  // Shorter fuse when there is nothing on screen to click at all.
  useEffect(() => {
    if (!step || showNext || found) return;
    const timerId = window.setTimeout(
      () => setShowNext(true),
      TOUR_MISSING_ANCHOR_MS,
    );
    return () => window.clearTimeout(timerId);
  }, [step, showNext, found]);

  const handleNext = useCallback(() => {
    if (!step) return;
    // The stall button does the thing it was waiting for, rather than just
    // skipping past it — otherwise the next step points at UI that never opened.
    if (step.fallbackClick && (step.advanceWhen?.length ?? 0) > 0) {
      const clicked = clickTourAnchor(step.fallbackClick);
      // `fallbackWaits` (step 5): the click opened the popup; the step now
      // waits for its close like a step the user clicked through himself.
      if (!stallAdvances(step, clicked)) return;
    }
    if (stepIndex + 1 >= stepCount) {
      finish();
      return;
    }
    useTourStore.getState().next(stepIndex);
  }, [step, stepIndex, stepCount, finish]);

  // Escape closes the tour — but only when no Radix dialog is open, since
  // Escape belongs to that dialog first. `isTrusted` keeps the synthetic
  // Escape `dismissSourceDialog` may dispatch from closing the tour with it.
  //
  // `window` + CAPTURE, not `document` + bubble: Radix closes the dialog from
  // its own document-capture listener and React flushes that close before a
  // bubble listener runs, so the old listener found no open dialog and ended
  // the tour on the very Escape that only closed the popup. From here the
  // dialog still reads as open. Decision + the second lock
  // (`defaultPrevented`) in `escapeEndsTour` (tour-logic.ts, tested).
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const dialogOpen =
        document.querySelector(
          "[role='dialog'][data-state='open']:not([data-tour-card])",
        ) !== null;
      if (escapeEndsTour(event, dialogOpen)) finish();
    };
    window.addEventListener("keydown", onKeyDown, { capture: true });
    return () => window.removeEventListener("keydown", onKeyDown, { capture: true });
  }, [finish]);

  // Radix's modal dialog marks every sibling of its content `aria-hidden`,
  // which would silence the card for screen-reader users during Act 3. Strip
  // it off our own root (attribute-only, no subtree — the spotlight's own
  // aria-hidden is intentional).
  useEffect(() => {
    const node = rootRef.current;
    if (!node) return;
    const strip = () => {
      if (node.hasAttribute("aria-hidden")) node.removeAttribute("aria-hidden");
    };
    strip();
    const observer = new MutationObserver(strip);
    observer.observe(node, {
      attributes: true,
      attributeFilter: ["aria-hidden"],
    });
    return () => observer.disconnect();
  }, []);

  if (!mounted || !step) return null;

  return createPortal(
    <div
      ref={rootRef}
      data-tour-root=""
      // pointer-events-none is the whole safety story: the app keeps every one
      // of its own clicks, and only TourCard opts back in.
      className="pointer-events-none fixed inset-0 z-[80]"
    >
      {!hidden && rect && <TourSpotlight rect={rect} />}
      {!hidden && (
        <TourCard
          step={step}
          stepNumber={stepIndex + 1}
          totalSteps={stepCount}
          rect={rect}
          settled={settled}
          isMobile={isMobile}
          isLast={stepIndex === stepCount - 1}
          showNext={showNext}
          onNext={handleNext}
          onSkip={finish}
          ariaLabel={TOUR_ARIA_LABEL[scriptKey]}
        />
      )}
    </div>,
    document.body,
  );
}
