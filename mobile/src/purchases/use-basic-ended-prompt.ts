import * as SecureStore from "expo-secure-store";
import { usePathname } from "expo-router";
import { useEffect } from "react";
import { AppState, Platform } from "react-native";

import { getAppOffers, getSubscription } from "@/api/payments";
import { useSession } from "@/auth/session-store";
import { modalCoordinator } from "@/lib/modal-coordinator";
import { useProfessionGate } from "@/profession/use-profession-gate";

import { basicEndedStorageKey, createBasicEndedPrompt } from "./basic-ended";
import { isIapEntryVisible, useIapEntryVisible } from "./entry";
import { openPaywall, PAYWALL_PATH } from "./open-paywall";

// The Basic-ended paywall (rules in `basic-ended.ts`), checked at launch and on
// every return to the foreground while signed in with purchase entry points
// visible. The "shown" flag lives in SecureStore, per user — the same store as
// the push one-shot flags (`src/push/storage.ts`).

const STORE_OPTS: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY,
};

function storageKey(userId: string): string {
  const key = basicEndedStorageKey(userId);
  if (!key) throw new Error("basic-ended: unusable user id");
  return key;
}

/** Where the user is now — the paywall is not pushed on top of itself. */
let currentPath = "";
/** A paywall waiting for the screen to be free (cancelled on unmount). */
let cancelPendingOpen: (() => void) | null = null;

function stillWanted(userId: string): boolean {
  const { status, user } = useSession.getState();
  return isIapEntryVisible() && status === "signedIn" && user?.user_id === userId && user.deletion_pending !== true;
}

// Module scope: «once per session» outlives a remount of the signed-in layout.
const prompt = createBasicEndedPrompt({
  getOffers: () => getAppOffers(Platform.OS === "ios" ? "apple" : "google"),
  getSubscription,
  readShown: (userId) => SecureStore.getItemAsync(storageKey(userId), STORE_OPTS),
  writeShown: async (userId, termKey) => {
    try {
      await SecureStore.setItemAsync(storageKey(userId), termKey, STORE_OPTS);
    } catch {
      // Worst case: one more prompt on a later launch.
    }
  },
  stillWanted,
  open: () => {
    const userId = useSession.getState().user?.user_id ?? "";
    cancelPendingOpen?.();
    // Never over another modal / sheet, or while one is settling (iOS refuses
    // a presentation over a dismissing modal).
    cancelPendingOpen = modalCoordinator.whenClear(() => {
      cancelPendingOpen = null;
      if (currentPath !== PAYWALL_PATH && stillWanted(userId)) openPaywall("basic_ended");
    });
  },
  now: Date.now,
});

/** Signed-in only; waits while «وش أقرب وصف لك؟» claims the screen (the web
 *  trigger waits for the onboarding dialog too). */
export function useBasicEndedPrompt(): void {
  const userId = useSession((s) => (s.status === "signedIn" ? (s.user?.user_id ?? null) : null));
  const entryVisible = useIapEntryVisible();
  const professionHold = useProfessionGate().hold;
  const pathname = usePathname();
  const ready = userId !== null && entryVisible && !professionHold;

  useEffect(() => {
    currentPath = pathname;
  }, [pathname]);

  useEffect(() => {
    if (!ready || userId === null) return undefined;
    void prompt.check(userId);
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") void prompt.check(userId);
    });
    return () => sub.remove();
  }, [ready, userId]);

  useEffect(
    () => () => {
      cancelPendingOpen?.();
      cancelPendingOpen = null;
    },
    [],
  );
}

/** Mounted once in the signed-in layout (never on the deletion-grace screen);
 *  its own component so a route change re-renders nothing else. */
export function BasicEndedPromptHost(): null {
  useBasicEndedPrompt();
  return null;
}
