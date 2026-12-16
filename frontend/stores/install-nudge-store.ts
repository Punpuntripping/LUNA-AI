import { create } from "zustand";
import { track } from "@/lib/analytics/client";
import { detectInstallPlatform } from "@/lib/install-app";
import { onAppInstalled } from "@/components/install/install-device-state";
import { selectIsAnyStreaming, useChatStore } from "@/stores/chat-store";
import { useEduStore } from "@/stores/edu-store";
import { useOnboardingStore } from "@/stores/onboarding-store";
import { usePromoStore } from "@/stores/promo-store";
import { useTourStore } from "@/stores/tour-store";

/**
 * The chat nudge engine — «تطبيق ريحان متاح الآن» since the store apps
 * (2026-12); it was «ثبّت ريحان على شاشتك الرئيسية» before.
 * Design: `.claude/plans/install_app_nudge.md` §B.
 *
 * Same shape as `edu-store`: `use-chat.ts` calls `noteTurn()` on `done` and
 * nothing else; every gate lives here and the card is a dumb renderer. The
 * per-device localStorage record and the install measurement (`app_installed`,
 * `standalone_session`) live in `components/install/install-device-state.ts`,
 * which importing this store loads.
 *
 * ⚠ `edu-store` imports THIS module too (its gate 5b). The cycle is safe only
 * because neither side touches the other at module load — keep it that way.
 */

const DAY_MS = 24 * 60 * 60 * 1000;
/** ✕ (or a store-badge click) ⇒ quiet for two weeks. */
const SNOOZE_MS = 14 * DAY_MS;
/** Three ignored shows ⇒ stop forever on this device. */
const MAX_IMPRESSIONS = 3;
/** The value moment — never on first load, only after real answers. */
const MIN_TURNS = 2;
/** Let the finished answer land before a card slides in beside it. */
const SHOW_DELAY_MS = 1500;

/**
 * The store-app offer keeps its OWN per-device record (2026-12). It must not
 * reuse `rayhan.install_nudge` (install-device-state.ts): that record still
 * carries the home-screen era's caps and snoozes, and its `done` flag means
 * "installed the web app" — exactly the people the store app is for. A fresh
 * key gives every device the new offer once, under the same caps.
 */
const STORE_NUDGE_KEY = "rayhan.store_app_nudge";

interface StoreNudgeState {
  impressions: number;
  snoozedUntil: number | null;
}

function readStoreNudge(): StoreNudgeState {
  const empty: StoreNudgeState = { impressions: 0, snoozedUntil: null };
  if (typeof window === "undefined") return empty;
  try {
    const raw = window.localStorage.getItem(STORE_NUDGE_KEY);
    if (!raw) return empty;
    const p = JSON.parse(raw) as Partial<StoreNudgeState> | null;
    if (!p || typeof p !== "object") return empty;
    return {
      impressions:
        typeof p.impressions === "number" && Number.isFinite(p.impressions)
          ? p.impressions
          : 0,
      snoozedUntil: typeof p.snoozedUntil === "number" ? p.snoozedUntil : null,
    };
  } catch {
    // Private mode / quota / corrupt JSON — a fresh device; the session cap
    // still bounds it to once per load.
    return empty;
  }
}

function writeStoreNudge(patch: Partial<StoreNudgeState>): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      STORE_NUDGE_KEY,
      JSON.stringify({ ...readStoreNudge(), ...patch }),
    );
  } catch {
    // Swallow — see above.
  }
}

/** Same probe as `edu-store`: any open Radix dialog/sheet or the mobile
 *  workspace overlay. A z-40 card must never land under one. */
function aModalIsOpen(): boolean {
  if (typeof document === "undefined") return false;
  return document.querySelector('[role="dialog"]') !== null;
}

/** The volatile gates — checked when the chain runs AND again at fire time. */
function competingSurfaceOpen(): boolean {
  if (useEduStore.getState().activeLesson !== null) return true;
  if (useOnboardingStore.getState().isOpen) return true;
  if (useTourStore.getState().isOpen) return true;
  if (usePromoStore.getState().isOpen) return true;
  if (selectIsAnyStreaming(useChatStore.getState())) return true;
  return aModalIsOpen();
}

interface InstallNudgeState {
  /** Completed answers in THIS page session. Deliberately not persisted. */
  turns: number;
  shownThisSession: boolean;
  /** The card is on screen. `edu-store` stands down while this is true. */
  isOpen: boolean;

  /** One completed answer. Call from the `done` SSE event. */
  noteTurn: () => void;
  maybeShow: () => void;
  /** ✕ — snooze 14 days. */
  dismiss: () => void;
  /** The card's call to action (a store badge; «كيف؟» before 2026-12) —
   *  close the card and snooze. Emits `install_nudge_how`. */
  how: () => void;
  /** A new stream started — hide, keeping the impression already counted. */
  hide: () => void;
}

export const useInstallNudgeStore = create<InstallNudgeState>((set, get) => ({
  turns: 0,
  shownThisSession: false,
  isOpen: false,

  noteTurn: () => {
    set((s) => ({ turns: s.turns + 1 }));
    get().maybeShow();
  },

  maybeShow: () => {
    const state = get();

    // 1 — retired with the store apps (2026-12): it held the card to phones
    //     because a home-screen install meant nothing on a desktop. The card
    //     now offers the store apps, and desktops get both badges + the QR.
    // 2 — retired with the store apps (2026-12): it skipped the installed
    //     web app. Someone using the home-screen web app is the best
    //     candidate for the store app, so they get the offer too.

    // 3–4 — device history for THIS offer (its own record): capped or snoozed
    const device = readStoreNudge();
    if (device.impressions >= MAX_IMPRESSIONS) return;
    if (device.snoozedUntil !== null && Date.now() < device.snoozedUntil) return;

    // 5 — the value moment
    if (state.turns < MIN_TURNS) return;

    // 6 — once per session
    if (state.shownThisSession || state.isOpen) return;

    // 7 — one teaching surface per session: a lesson shown (or showing) this
    //     session owns it, and so does anything the user has open.
    const edu = useEduStore.getState();
    if (edu.shownThisSession.length > 0) return;
    if (competingSurfaceOpen()) return;

    // 8 — the edu day rule, loosely: a lesson within 24h means this user was
    //     taught something recently enough.
    if (edu.lastShownAt !== null && Date.now() - edu.lastShownAt < DAY_MS) return;

    // Claim the session slot now so a second `done` inside the delay cannot
    // schedule a duplicate.
    set({ shownThisSession: true });

    const show = () => {
      // Re-check at fire time — a lesson, dialog or new stream may have won
      // the screen during the delay. A lost race forfeits this session.
      if (competingSurfaceOpen()) return;
      if (useEduStore.getState().shownThisSession.length > 0) return;
      writeStoreNudge({ impressions: readStoreNudge().impressions + 1 });
      set({ isOpen: true });
      track("install_nudge_shown", { platform: detectInstallPlatform() });
    };

    if (typeof window !== "undefined") {
      window.setTimeout(show, SHOW_DELAY_MS);
    }
  },

  dismiss: () => {
    writeStoreNudge({ snoozedUntil: Date.now() + SNOOZE_MS });
    set({ isOpen: false });
    track("install_nudge_dismissed");
  },

  how: () => {
    writeStoreNudge({ snoozedUntil: Date.now() + SNOOZE_MS });
    set({ isOpen: false });
    track("install_nudge_how", { platform: detectInstallPlatform() });
  },

  hide: () => {
    if (get().isOpen) set({ isOpen: false });
  },
}));

// Installed from anywhere (our button or Chrome's own menu) ⇒ drop the card.
onAppInstalled(() => useInstallNudgeStore.getState().hide());
