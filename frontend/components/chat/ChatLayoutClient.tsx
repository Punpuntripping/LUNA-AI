"use client";

import { useCallback, useEffect, useRef, type CSSProperties } from "react";
import { useParams } from "next/navigation";
import { PanelRightOpen } from "lucide-react";
import { Sidebar } from "@/components/sidebar/Sidebar";
import { WorkspacePane } from "@/components/workspace/WorkspacePane";
import { PromoCodePopup } from "@/components/promo/PromoCodePopup";
import { OnboardingDialog } from "@/components/onboarding/OnboardingDialog";
import { IntroOfferDialog } from "@/components/promo/IntroOfferDialog";
import { BasicEndedOfferTrigger } from "@/components/promo/BasicEndedOfferTrigger";
import { AnnouncementPopup } from "@/components/announcements/AnnouncementPopup";
import TourOverlay from "@/components/tour/TourOverlay";
import { EduLessonHost } from "@/components/edu/EduLessonHost";
import { InstallNudgeCard } from "@/components/install/InstallNudgeCard";
import type { ImperativePanelHandle } from "react-resizable-panels";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import { useChatStore } from "@/stores/chat-store";
import { useSidebarStore } from "@/stores/sidebar-store";
import { useIsMobile } from "@/hooks/use-media-query";
import { useOpenDraft } from "@/hooks/use-open-draft";
import { CHAT_DOCK_HEIGHT_VAR } from "@/components/chat/FollowUpDock";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface ChatLayoutClientProps {
  children: React.ReactNode;
}

export function ChatLayoutClient({ children }: ChatLayoutClientProps) {
  const params = useParams();
  const conversationId = params?.id as string | undefined;
  const isWorkspaceOpen = useChatStore(
    (s) =>
      (conversationId
        ? s.workspaceByConversation[conversationId]?.isOpen
        : false) ?? false,
  );
  const splitRatio = useChatStore((s) => s.splitRatio);
  const setSplitRatio = useChatStore((s) => s.setSplitRatio);
  // `requestChatShare` (a legal analysis / «بحث شامل» / writer output opening)
  // resizes an already-open split; a pane that opens now mounts at splitRatio.
  const splitRequestSeq = useChatStore((s) => s.splitRequestSeq);
  const chatPanelRef = useRef<ImperativePanelHandle>(null);
  useEffect(() => {
    if (splitRequestSeq === 0) return;
    chatPanelRef.current?.resize(useChatStore.getState().splitRatio);
  }, [splitRequestSeq]);
  const isSidebarOpen = useSidebarStore((s) => s.isOpen);
  const setSidebarOpen = useSidebarStore((s) => s.setOpen);
  const isMobile = useIsMobile();

  // A workspace item arriving mid-stream auto-opens the pane (use-chat.ts,
  // `workspace_item_created`). On a phone the resizable split would give each
  // side ~190px, so below `md` the workspace becomes a full-viewport overlay
  // instead and the chat stays mounted underneath it.
  const showSplit = isWorkspaceOpen && conversationId && !isMobile;
  const showOverlay = isWorkspaceOpen && conversationId && isMobile;

  const closeWorkspace = useChatStore((s) => s.closeWorkspace);

  // A phone reading a draft: the overlay ends above the chat's own message box
  // (or the writer's questions), so a change is asked for without leaving it.
  const draftOpen = useOpenDraft(conversationId) !== null;
  const docked = Boolean(showOverlay && draftOpen);
  // …except when the chat has something to say that only it can show: a failed
  // or refused send.
  const hasChatNotice = useChatStore((s) =>
    conversationId
      ? Boolean(s.errorByConversation[conversationId] || s.noticeByConversation[conversationId])
      : false,
  );
  useEffect(() => {
    if (docked && hasChatNotice && conversationId) closeWorkspace(conversationId);
    // Only when a notice ARRIVES: a draft opened while one shows stays open.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasChatNotice]);

  // Full page (WorkspacePane «توسيع», and the «بحث شامل» merged answer): the
  // opened item takes the whole page — the chat panel is hidden (kept mounted,
  // so a streaming reply goes on) and the sidebar folds. Leaving full page
  // gives the sidebar back if it was open before.
  const isExpanded = useChatStore(
    (s) =>
      (conversationId
        ? s.workspaceByConversation[conversationId]?.expanded
        : false) ?? false,
  );
  const setWorkspaceExpanded = useChatStore((s) => s.setWorkspaceExpanded);
  const fullPage = Boolean(showSplit && isExpanded);
  const sidebarBeforeFullPage = useRef<boolean | null>(null);
  useEffect(() => {
    if (fullPage) {
      if (sidebarBeforeFullPage.current === null) {
        sidebarBeforeFullPage.current = useSidebarStore.getState().isOpen;
        setSidebarOpen(false);
      }
      return;
    }
    if (sidebarBeforeFullPage.current !== null) {
      if (sidebarBeforeFullPage.current) setSidebarOpen(true);
      sidebarBeforeFullPage.current = null;
    }
  }, [fullPage, setSidebarOpen]);

  // Esc leaves full page — unless it belongs to something else: a dialog or
  // menu open on top (Radix closes it on the same key), or typing.
  useEffect(() => {
    if (!fullPage || !conversationId) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      const target = e.target as HTMLElement | null;
      if (target?.closest("input, textarea, select, [contenteditable='true']")) return;
      // The «أسئلة المتابعة» sheet is not "on top": it lives in the chat
      // column, which full page hides. It must not swallow this key.
      if (
        document.querySelector(
          "[role='dialog']:not([data-follow-up-sheet]), [role='menu'], [role='listbox']",
        )
      ) {
        return;
      }
      setWorkspaceExpanded(conversationId, false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [fullPage, conversationId, setWorkspaceExpanded]);

  /**
   * Dismissal contract for the full-viewport mobile overlay: Android back,
   * Escape, and a page that cannot scroll underneath it.
   *
   * The back button is the important one — on a phone the overlay covers the
   * whole conversation, and the system back gesture is what every user reaches
   * for first. Without an entry of our own on the history stack it exited the
   * conversation entirely, losing the thread they were reading.
   *
   * The pushed state is MERGED into whatever the App Router put there
   * (`__NA`, the private tree): the URL is unchanged, so Next's entry stays
   * valid and only gains a marker. On any other kind of dismissal the cleanup
   * pops our entry back off, so «رجوع» never has to be pressed twice.
   */
  useEffect(() => {
    if (!showOverlay || !conversationId) return;

    const href = window.location.href;
    window.history.pushState(
      { ...(window.history.state as Record<string, unknown> | null), wsOverlay: true },
      "",
    );

    const close = () => closeWorkspace(conversationId);
    const handlePopState = () => close();
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };

    window.addEventListener("popstate", handlePopState);
    window.addEventListener("keydown", handleKeyDown);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    return () => {
      window.removeEventListener("popstate", handlePopState);
      window.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
      // Closed by something other than Back (the X, a nav, the desktop
      // breakpoint) → our entry is still on top; drop it. The URL guard keeps
      // this from undoing a real navigation that unmounted the overlay.
      const state = window.history.state as { wsOverlay?: boolean } | null;
      if (state?.wsOverlay && window.location.href === href) {
        window.history.back();
      }
    };
  }, [showOverlay, conversationId, closeWorkspace]);

  const handleLayout = useCallback(
    (sizes: number[]) => {
      // ``sizes`` is [chat, workspace]; we store the chat-side ratio.
      if (sizes.length >= 1 && Number.isFinite(sizes[0])) {
        setSplitRatio(sizes[0]);
      }
    },
    [setSplitRatio],
  );

  return (
    <div className="flex h-dvh overflow-hidden bg-background">
      {/* Sidebar — in RTL, this renders on the right side */}
      <Sidebar />

      {/* Main content area */}
      <main className="relative flex-1 flex min-w-0 overflow-hidden">
        {/* Floating sidebar toggle — DESKTOP ONLY. Below `md` the sidebar
            renders its own fixed hamburger (Sidebar.tsx), and this one stacked
            on top of it at the same corner, intercepting the taps meant for it.
            Gated twice on purpose: `!isMobile` keeps it out of the tree, and
            `max-md:hidden` covers the pre-hydration frame. */}
        {!isSidebarOpen && !isMobile && (
          <Button
            variant="ghost"
            size="icon"
            className="absolute top-3 start-3 z-30 h-9 w-9 text-muted-foreground hover:text-foreground max-md:hidden"
            onClick={() => setSidebarOpen(true)}
            aria-label="فتح الشريط الجانبي"
          >
            <PanelRightOpen className="h-5 w-5" />
          </Button>
        )}

        {showSplit ? (
          <ResizablePanelGroup
            direction="horizontal"
            onLayout={handleLayout}
            className="flex-1"
          >
            {/* Full page: the chat panel and the handle are display:none, so
                the workspace panel (flex-grow) fills the row alone — the sizes
                and the saved split ratio are untouched. */}
            <ResizablePanel
              ref={chatPanelRef}
              defaultSize={splitRatio}
              minSize={25}
              id="chat"
              className={cn(fullPage && "hidden")}
            >
              <div className="flex h-full flex-col min-w-0 overflow-hidden">
                {children}
              </div>
            </ResizablePanel>
            <ResizableHandle withHandle className={cn(fullPage && "hidden")} />
            <ResizablePanel
              defaultSize={100 - splitRatio}
              minSize={25}
              id="workspace"
            >
              <WorkspacePane conversationId={conversationId} />
            </ResizablePanel>
          </ResizablePanelGroup>
        ) : (
          <div className="flex flex-1 flex-col min-w-0 overflow-hidden">
            {children}
          </div>
        )}
      </main>

      {/* Mobile workspace — full-viewport overlay.
          z-[60] deliberately clears the sidebar drawer and its floating menu
          button (both z-50): the full-screen workspace is a focused mode, and
          the X in `PaneHeader` (closeWorkspace) is the way back to the chat.

          ⚠ 60 is a CEILING for app chrome, not a floor. Every portalled Radix
          layer in `components/ui` sits at z-[70] precisely so the surfaces
          opened from inside this overlay — «عرض المصدر», the add-item menu, the
          item action bar — render ABOVE it. When they sat at z-50 the dialog
          opened underneath this div: invisible, while Radix put
          `pointer-events: none` on <body> and locked scroll, so the whole app
          went dead with no tappable way out. Anything new added here must stay
          under 70.
          Safe-area padding is required because `viewportFit: "cover"` lets the
          page paint under the notch and the home indicator. */}
      {showOverlay && (
        <div
          className="wi-surface fixed inset-0 z-[60] flex flex-col bg-background md:hidden"
          style={{
            bottom: docked ? `var(${CHAT_DOCK_HEIGHT_VAR}, 0px)` : undefined,
            paddingTop: "env(safe-area-inset-top)",
            // The dock below carries the inset itself.
            paddingBottom: docked ? undefined : "env(safe-area-inset-bottom)",
            // The draft's own action bar is `fixed`: it sits on top of the dock.
            ...(docked
              ? ({
                  "--action-bar-bottom": `var(${CHAT_DOCK_HEIGHT_VAR}, 0px)`,
                  "--action-bar-inset": "0px",
                } as CSSProperties)
              : {}),
            paddingLeft: "env(safe-area-inset-left)",
            paddingRight: "env(safe-area-inset-right)",
          }}
          role="dialog"
          aria-modal={docked ? "false" : "true"}
          aria-label="لوحة العناصر"
        >
          <WorkspacePane conversationId={conversationId} />
        </div>
      )}

      {/* «عندك رمز تفعيل؟» — the two-week activation-code campaign, and the
          HIGHEST-priority chrome in this file: it is the only surface here the
          user may have arrived specifically to use, holding a code off a
          WhatsApp message. Self-gating on plan, on a once-per-account
          preference, and on a hard-coded window that expires the whole campaign
          without a deploy (`components/promo/promo-campaign.ts`). Its sibling
          below stands down while it is owed. */}
      <PromoCodePopup />

      {/* «وش أقرب وصف لك؟» — the profession question, the only first-run left
          after the 4-step tour was retired. Self-gating; renders nothing once
          answered (and once more for a stored «declined»). */}
      <OnboardingDialog />

      {/* The profession offer (Pro tier 1) — opened by the dialog above right
          after an eligible profession answer is saved; never on screen together
          with it. Also (re)loads the caller's offer eligibility for the quota
          wall. */}
      <IntroOfferDialog />

      {/* …and opened once more when the caller's Basic term has ended
          (`reason: "basic_ended"`), once per ended term. Renders null; waits
          out the three dialogs above and any other open dialog. */}
      <BasicEndedOfferTrigger />

      {/* «رسائل ريحان» — every unread announcement pops up once (oldest first),
          and only when no other dialog is on screen: it waits out the three
          above rather than stacking on them. Renders null otherwise. */}
      <AnnouncementPopup />

      {/* «جولة المخرجات» — the 5-step coach-mark tour over the shared demo
          conversation. Also self-gating and also renders null when closed, so
          it mounts unconditionally beside its sibling above.

          The two must never share the screen: the tour gates on
          `preferences.tour_workspace_seen !== true` AND a successful hydrate
          AND «اتعرف على ريحان» being closed (plan §8). Both flags fail CLOSED
          on a hydrate failure — `preferences-store` defaults them to `true` —
          so an API blip can never re-nag an existing user.

          Its root sits at z-[80]: above the mobile workspace overlay (z-[60])
          and above every portalled Radix layer (z-[70]), because Act 3 points
          INSIDE the «عرض المصدر» dialog. */}
      <TourOverlay />

      {/* «سلسلة تعلّم ريحان» — one lesson every 4 completed turns, in syllabus
          order, once each. Self-gating and renders null almost always; every
          rule lives in `edu-store`. Deliberately the LOWEST-priority chrome in
          this file (the card is z-40): it is the one surface here the user did
          not ask for, and the engine refuses to show it while any of the three
          above are open. */}
      <EduLessonHost />

      {/* «ثبّت ريحان على شاشتك الرئيسية» — phones only, after 2 completed
          answers, once per session, 14-day snooze. Same slot and z-40 as the
          lesson card, and the two engines gate on each other so they never
          stack (`install-nudge-store` ↔ `edu-store` gate 5b). */}
      <InstallNudgeCard />

      {/* «حدود الاستخدام» / «إعدادات المحادثة» are NOT mounted here. They hang
          off `Sidebar` (see SidebarDialogs) so they also exist on /templates,
          /blogs and /library/mine, which render the same sidebar through
          SidebarPageShell. Mounting them here as well would double-mount. */}
    </div>
  );
}
