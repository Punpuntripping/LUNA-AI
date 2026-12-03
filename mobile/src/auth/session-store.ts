import { create } from "zustand";

import { LEGAL_VERSION, type AuthResponse, type ProfessionAnswer, type SignupResponse, type User } from "@contracts";

import * as authApi from "@/api/auth";
import { ApiError, errorMessage, MSG_UNKNOWN } from "@/api/errors";
import { chatEngine } from "@/chat/chat-engine";
import { queryClient } from "@/lib/query-client";
import { useProfessionPrompt } from "@/profession/store";
import { purchasesIdentity } from "@/purchases/identity";
import { identifyPurchaser, resetPurchaser } from "@/purchases/sdk";
import { unregisterPushOnSignOut } from "@/push/registration";
import { wipePushStorage } from "@/push/storage";
import { useComposerDrafts } from "@/stores/composer-drafts";

import {
  cancelProactiveRefresh,
  isAccessTokenStale,
  refreshAccessToken,
  replaceTokens,
  scheduleProactiveRefresh,
  SessionExpiredError,
  setSessionExpiredHandler,
} from "./refresh";
import { clearTokens, getAccessToken, getRefreshToken, setAccessToken, setRefreshToken, wipeIfFreshInstall } from "./token-store";

/**
 * - `booting`      cold start in progress (splash stays up)
 * - `signedOut`    no session → (auth) screens
 * - `signedIn`     session + profile → (app) screens
 * - `unavailable`  a refresh token exists but the server could not be reached
 *                  (offline / 503). The session is KEPT; the user can retry.
 */
export type SessionStatus = "booting" | "signedOut" | "signedIn" | "unavailable";

export interface SignupInput {
  email: string;
  password: string;
  fullName: string;
  marketingOptIn: boolean;
}

interface SessionState {
  status: SessionStatus;
  user: User | null;
  /** Arabic reason shown on the `unavailable` screen. */
  unavailableMessage: string | null;

  bootstrap: () => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  loginWithOtp: (email: string, code: string) => Promise<void>;
  /** Resolves to "verify" when an emailed code must be confirmed next. */
  signup: (input: SignupInput) => Promise<"verify" | "signedIn">;
  verifySignup: (email: string, code: string) => Promise<void>;
  /** Emailed reset code + new password → signed in. */
  resetPassword: (email: string, code: string, newPassword: string) => Promise<void>;
  /** Signed in: emailed code + new password → the backend's NEW session
   *  replaces the current one (same /auth/password/reset route). */
  changePassword: (code: string, newPassword: string) => Promise<void>;
  refreshUser: () => Promise<void>;
  /** «وش أقرب وصف لك؟» — optimistic local update, then PATCH /auth/profession.
   *  Resolves true only if the server saved it; never throws (web saveProfession). */
  saveProfession: (group: ProfessionAnswer, label: string | null) => Promise<boolean>;
  restoreAccount: () => Promise<void>;
  /** «بماذا تحب أن نناديك؟» — `null` clears it. Throws on failure (the screen
   *  reports it); the server's resolved `call_name` lands in the user. */
  savePreferredName: (name: string | null) => Promise<void>;
  /** Ends every session, then signs this device out. Throws if the server refused. */
  logoutAll: () => Promise<void>;
  /** Schedules deletion (30-day grace), then signs this device out. Throws on refusal. */
  deleteAccount: (password?: string) => Promise<void>;
  /** Called when the app returns to the foreground. */
  resume: () => Promise<void>;
  logout: () => Promise<void>;
}

const normaliseEmail = (email: string) => email.trim().toLowerCase();

/** `resume()` re-reads /auth/me at most this often (foreground ↔ background flaps). */
const FOREGROUND_ME_MIN_GAP_MS = 60_000;
let lastForegroundMeAt = 0;

export const useSession = create<SessionState>((set, get) => {
  /** The one post-login path for every grant (password, code, signup, reset). */
  async function establishSession(res: AuthResponse): Promise<void> {
    // Persist the refresh token FIRST — see refresh.ts.
    await setRefreshToken(res.refresh_token);
    setAccessToken(res.access_token);
    scheduleProactiveRefresh(res.access_token);
    set({ status: "signedIn", user: res.user, unavailableMessage: null });
    // The login payload omits plan/paid fields — fill them from /me.
    get().refreshUser().catch(() => undefined);
  }

  /** Signed-in counterpart of establishSession: new tokens, same status. The
   *  login payload omits plan/paid fields, so keep the known ones until /me. */
  async function replaceSession(res: AuthResponse): Promise<void> {
    const previous = getAccessToken();
    await replaceTokens(res);
    set((s) => ({ user: s.user ? { ...s.user, ...res.user } : res.user }));
    get().refreshUser().catch(() => undefined);
    // Best-effort: revoke the session we just replaced (its refresh token is
    // already overwritten here). Plain request with the OLD token — never a
    // refresh, never a logout of the new session.
    if (previous) authApi.logout(previous).catch(() => undefined);
  }

  function signedOut(): void {
    // Abort every in-flight send and drop live chat state before the cache:
    // nothing of this account may survive into the next one.
    chatEngine.reset();
    useComposerDrafts.getState().clear();
    useProfessionPrompt.getState().reset();
    // RevenueCat back to anonymous, purchases off (never throws).
    void resetPurchaser();
    queryClient.clear();
    set({ status: "signedOut", user: null, unavailableMessage: null });
  }

  /** Local teardown after the server already ended this session (logout-all,
   *  account deletion). */
  async function leaveDevice(): Promise<void> {
    const token = getAccessToken();
    cancelProactiveRefresh();
    await unregisterPushOnSignOut(token).catch(() => undefined);
    await clearTokens();
    signedOut();
  }

  setSessionExpiredHandler(signedOut);

  return {
    status: "booting",
    user: null,
    unavailableMessage: null,

    bootstrap: async () => {
      // Push state lives in the keychain too — a reinstall starts clean.
      if (await wipeIfFreshInstall()) await wipePushStorage();
      if (!(await getRefreshToken())) {
        set({ status: "signedOut" });
        return;
      }
      try {
        await refreshAccessToken();
        const user = await authApi.fetchMe();
        set({ status: "signedIn", user, unavailableMessage: null });
        // RevenueCat gets /me's opaque purchases_user_id — never user_id / the auth id.
        void identifyPurchaser(purchasesIdentity(user));
      } catch (err) {
        if (err instanceof SessionExpiredError) {
          signedOut();
          return;
        }
        if (err instanceof ApiError && err.kind === "http" && err.status === 401) {
          signedOut();
          return;
        }
        set({ status: "unavailable", unavailableMessage: errorMessage(err, MSG_UNKNOWN) });
      }
    },

    login: async (email, password) => {
      await establishSession(await authApi.login({ email: normaliseEmail(email), password }));
    },

    loginWithOtp: async (email, code) => {
      await establishSession(await authApi.verifyOtp({ email: normaliseEmail(email), code }));
    },

    signup: async ({ email, password, fullName, marketingOptIn }) => {
      const res: SignupResponse = await authApi.signup({
        email: normaliseEmail(email),
        password,
        full_name: fullName.trim(),
        terms_version: LEGAL_VERSION,
        marketing_opt_in: marketingOptIn,
      });
      if (authApi.isAuthResponse(res)) {
        await establishSession(res);
        return "signedIn";
      }
      return "verify";
    },

    verifySignup: async (email, code) => {
      await establishSession(await authApi.verifySignup({ email: normaliseEmail(email), code }));
    },

    resetPassword: async (email, code, newPassword) => {
      await establishSession(
        await authApi.resetPassword({ email: normaliseEmail(email), code, new_password: newPassword }),
      );
    },

    changePassword: async (code, newPassword) => {
      const email = get().user?.email;
      // Unreachable while signed in; errorMessage() maps it to MSG_UNKNOWN.
      if (!email) throw new Error("no signed-in email");
      // auth:false inside resetPassword — a wrong code (401) can never be
      // mistaken for an expired session and log the user out.
      await replaceSession(
        await authApi.resetPassword({ email: normaliseEmail(email), code, new_password: newPassword }),
      );
    },

    refreshUser: async () => {
      const user = await authApi.fetchMe();
      set({ user });
      // Every sign-in path lands here (establishSession → refreshUser): /me's purchases_user_id.
      if (get().status === "signedIn") void identifyPurchaser(purchasesIdentity(user));
    },

    saveProfession: async (group, label) => {
      const current = get().user;
      if (!current) return false;
      set({ user: { ...current, profession_group: group, profession_label: label } });
      try {
        await authApi.updateProfession({ profession_group: group, profession_label: label });
        return true;
      } catch {
        // Swallowed, like the web: the optimistic user keeps the question shut
        // for this session; the DB stays as it was, so it is asked again later.
        return false;
      }
    },

    restoreAccount: async () => {
      await authApi.restoreAccount();
      await get().refreshUser();
    },

    savePreferredName: async (name) => {
      const saved = await authApi.updatePreferredName(name);
      const current = get().user;
      if (current) set({ user: { ...current, preferred_name: saved.preferred_name, call_name: saved.call_name } });
    },

    // Unlike logout(), a server failure is NOT swallowed: the point is ending
    // the other sessions / scheduling the deletion. The push token is removed
    // best-effort afterwards (the session may already be revoked — same
    // outcome as a forced sign-out, owner decision O4).
    logoutAll: async () => {
      await authApi.logoutAll();
      await leaveDevice();
    },

    deleteAccount: async (password) => {
      await authApi.deleteAccount(password);
      await leaveDevice();
    },

    resume: async () => {
      const { status } = get();
      if (status === "unavailable") {
        await get().bootstrap();
        return;
      }
      if (status === "signedIn" && isAccessTokenStale(getAccessToken())) {
        // Outage keeps the session; expiry is routed by the handler.
        await refreshAccessToken().catch(() => undefined);
      }
      // Back in the foreground: the plan may have changed elsewhere (web
      // checkout, store, an admin grant). /me carries `paid_features`, which
      // keys the references cache — without this an upgrade showed «المراجع»
      // locked until the app restarted (owner 2026-12-03). At most once a minute.
      if (get().status === "signedIn" && Date.now() - lastForegroundMeAt >= FOREGROUND_ME_MIN_GAP_MS) {
        lastForegroundMeAt = Date.now();
        await get().refreshUser().catch(() => undefined);
      }
    },

    // Manual sign-out only (a forced one goes through signedOut() directly and
    // leaves the push token on the server — owner decision O4).
    logout: async () => {
      const token = getAccessToken();
      cancelProactiveRefresh();
      // This device stops getting this account's pushes — best-effort and
      // bounded, while the session is still valid.
      await unregisterPushOnSignOut(token);
      if (token) {
        // Always 200 server-side; a failure here must not keep anyone signed in.
        await authApi.logout(token).catch(() => undefined);
      }
      await clearTokens();
      signedOut();
    },
  };
});
