import { create } from "zustand";
import type { DetailLevel, UserPreferencesData } from "@/types";
import { preferencesApi, ApiClientError } from "@/lib/api";
import { useEduStore } from "@/stores/edu-store";
import type { DemoKey } from "@/lib/contracts/conversations";
import {
  hiddenDemoKeysFromPreferences,
  hiddenDemoKeysPatch,
  withHiddenDemoKey,
} from "@/lib/demo-conversations";

const DEFAULT_DETAIL_LEVEL: DetailLevel = "medium";
const NO_HIDDEN_DEMOS: readonly DemoKey[] = [];
const VALID_DETAIL_LEVELS: readonly DetailLevel[] = ["low", "medium", "high"] as const;

// وضع السرية defaults to ON (privacy-by-default decision). Absent/undefined in
// the stored JSONB blob → true. Only an explicit `false` disables it.
const DEFAULT_PRIVACY_MASKING = true;

function coerceDetailLevel(value: unknown): DetailLevel {
  if (typeof value === "string" && (VALID_DETAIL_LEVELS as readonly string[]).includes(value)) {
    return value as DetailLevel;
  }
  return DEFAULT_DETAIL_LEVEL;
}

function coercePrivacyMasking(value: unknown): boolean {
  if (typeof value === "boolean") {
    return value;
  }
  return DEFAULT_PRIVACY_MASKING;
}

interface PreferencesState {
  detailLevel: DetailLevel;
  privacyMasking: boolean;
  /**
   * «جولة المخرجات» — the coach-mark tour over the shared demo conversation.
   * Fail-closed: defaults to true (= seen) so an API blip can never re-nag an
   * existing user. Only an explicit absent/false value from a SUCCESSFUL
   * hydrate opens it, and only while the profession dialog is closed (never
   * both on screen at once).
   */
  tourWorkspaceSeen: boolean;
  /**
   * D8: the demos the user pressed «إخفاء» on, by demo key — each of the two
   * shared demos is hidden on its own (shamil_demo_tour.md; the old
   * `demo_conversation_hidden` boolean reads as `"workspace"` — see
   * `lib/demo-conversations.ts`). Fail-OPEN (defaults to empty = all visible)
   * — the opposite of the flag above on purpose: this hides rows rather than
   * opening a modal, and wrongly hiding a conversation off a failed hydrate is
   * worse than showing furniture twice.
   */
  hiddenDemoKeys: readonly DemoKey[];
  /**
   * «عندك رمز تفعيل؟» — the two-week activation-code popup has been resolved
   * for this account (redeemed OR dismissed; see `PromoCodePopup`).
   *
   * Fail-closed like the two tour flags: defaults to true (= resolved) so a
   * failed hydrate can never flash a promo modal at someone, and only an
   * explicit absent/false from a SUCCESSFUL read opens it.
   */
  promoCodePopupSeen: boolean;
  /**
   * The ONE re-ask of the profession question for an account whose stored
   * answer is «declined» has happened — picked or dismissed
   * (`.claude/plans/profession_intro_offer.md` §4.8).
   *
   * Fail-closed like the flags above: defaults to true (= done) so a failed
   * hydrate can never re-open the question, and only an explicit absent/false
   * from a SUCCESSFUL read lets `OnboardingDialog` ask once more.
   */
  professionReaskDone: boolean;
  /**
   * The `basic_ended_at` the Basic-ended profession-offer popup was last shown
   * for (`intro_offer_basic_prompt_at`; pricing_campaigns_v2 §3).
   *
   * Fail-closed like the flags above, in the only shape a string allows:
   * `undefined` = NOT KNOWN (before hydrate, or after a FAILED one) and the
   * popup must not open; `null` = known, never shown; a string = the value last
   * shown. Only a SUCCESSFUL hydrate turns `undefined` into something else.
   */
  introOfferBasicPromptAt: string | null | undefined;
  isHydrated: boolean;
  isSaving: boolean;
  error: string | null;

  /** One-shot hydration from the backend. Safe to call multiple times. */
  hydrate: () => Promise<void>;
  /** Optimistically update detail level; PATCH /preferences; rollback on failure. */
  setDetailLevel: (level: DetailLevel) => Promise<void>;
  /** Optimistically update وضع السرية; PATCH /preferences; rollback on failure. */
  setPrivacyMasking: (enabled: boolean) => Promise<void>;
  /** Mark «جولة المخرجات» as seen (finish OR skip); PATCH /preferences with no
   *  rollback — worst case the tour offers itself once more next login. */
  markTourWorkspaceSeen: () => Promise<void>;
  /** «إخفاء» one shared demo conversation for THIS user only (D8). */
  hideDemoConversation: (key: DemoKey) => Promise<void>;
  /** Resolve the «عندك رمز تفعيل؟» popup — written on EVERY exit path, so the
   *  campaign asks at most once per account. */
  markPromoCodePopupSeen: () => Promise<void>;
  /** Close the «declined» re-ask for good — written on EVERY exit of that run. */
  markProfessionReaskDone: () => Promise<void>;
  /** Remember that the Basic-ended offer popup was shown for `basicEndedAt`. */
  markIntroOfferBasicPromptShown: (basicEndedAt: string) => Promise<void>;
  /** Clear the last error (e.g. after the user dismisses a toast). */
  clearError: () => void;
  /** Reset to defaults (used on logout). */
  reset: () => void;
}

export const usePreferencesStore = create<PreferencesState>((set, get) => ({
  detailLevel: DEFAULT_DETAIL_LEVEL,
  privacyMasking: DEFAULT_PRIVACY_MASKING,
  tourWorkspaceSeen: true,
  hiddenDemoKeys: NO_HIDDEN_DEMOS,
  promoCodePopupSeen: true,
  professionReaskDone: true,
  introOfferBasicPromptAt: undefined,
  isHydrated: false,
  isSaving: false,
  error: null,

  clearError: () => set({ error: null }),

  reset: () => {
    set({
      detailLevel: DEFAULT_DETAIL_LEVEL,
      privacyMasking: DEFAULT_PRIVACY_MASKING,
      tourWorkspaceSeen: true,
      hiddenDemoKeys: NO_HIDDEN_DEMOS,
      promoCodePopupSeen: true,
      professionReaskDone: true,
      introOfferBasicPromptAt: undefined,
      isHydrated: false,
      isSaving: false,
      error: null,
    });
    // Logout. Piggy-backing on this reset (rather than editing auth-store)
    // covers every teardown path at once — `teardownSession()` and the
    // no-session branch of the restore probe both land here. Without it the
    // next user to sign in on this browser inherits the previous one's turn
    // count and lesson history.
    useEduStore.getState().reset();
  },

  hydrate: async () => {
    try {
      const data = await preferencesApi.get();
      const prefs: UserPreferencesData = data.preferences ?? {};
      set({
        detailLevel: coerceDetailLevel(prefs.detail_level),
        privacyMasking: coercePrivacyMasking(prefs.privacy_masking),
        tourWorkspaceSeen: prefs.tour_workspace_seen === true,
        hiddenDemoKeys: hiddenDemoKeysFromPreferences(prefs),
        promoCodePopupSeen: prefs.promo_code_popup_seen === true,
        professionReaskDone: prefs.profession_reask_done === true,
        introOfferBasicPromptAt:
          typeof prefs.intro_offer_basic_prompt_at === "string"
            ? prefs.intro_offer_basic_prompt_at
            : null,
        isHydrated: true,
        error: null,
      });
      // «سلسلة تعلّم ريحان» rides THIS read — the edu keys (`edu_turns`,
      // `edu_last_shown_at`, `edu_<lesson>`) are in the same blob, so the
      // series costs zero extra requests.
      useEduStore.getState().hydrateFrom(prefs);
    } catch (err) {
      // Hydration failures are silent — fall back to defaults but mark hydrated
      // so the toggle is not stuck in a loading state.
      set({
        detailLevel: DEFAULT_DETAIL_LEVEL,
        privacyMasking: DEFAULT_PRIVACY_MASKING,
        // Fail-closed: never open a tour off a failed hydrate.
        tourWorkspaceSeen: true,
        // Fail-open: never hide the user's demo rows off a failed hydrate.
        hiddenDemoKeys: NO_HIDDEN_DEMOS,
        // Fail-closed again: never open the promo popup off a failed hydrate.
        promoCodePopupSeen: true,
        // …and never re-ask the profession question off one either.
        professionReaskDone: true,
        // …nor open the Basic-ended offer: "not known" keeps it shut.
        introOfferBasicPromptAt: undefined,
        isHydrated: true,
        error:
          err instanceof ApiClientError
            ? err.message
            : "تعذر تحميل إعدادات المستخدم",
      });
      // Fail CLOSED, same principle as the two tour flags above: `null` marks
      // every lesson seen so the series stays silent this session. Teaching off
      // a failed read would re-nag users who finished the syllabus long ago.
      useEduStore.getState().hydrateFrom(null);
    }
  },

  setDetailLevel: async (level: DetailLevel) => {
    const previous = get().detailLevel;
    if (previous === level) return;

    // Optimistic update
    set({ detailLevel: level, isSaving: true, error: null });

    try {
      await preferencesApi.update({ detail_level: level });
      set({ isSaving: false });
    } catch (err) {
      // Rollback on failure
      const message =
        err instanceof ApiClientError
          ? err.message
          : "تعذر حفظ مستوى التفصيل. حاول مرة أخرى.";
      set({ detailLevel: previous, isSaving: false, error: message });
    }
  },

  markTourWorkspaceSeen: async () => {
    if (get().tourWorkspaceSeen) return;
    set({ tourWorkspaceSeen: true });
    try {
      // FLAT key — `merge_preferences` is a SHALLOW merge, so nesting this
      // under a `tour: {…}` object would let one tab's write clobber every
      // sibling preference another tab set ([[project_edu_popups]]).
      await preferencesApi.update({ tour_workspace_seen: true });
    } catch {
      // Swallow — keep the local flag so the tour doesn't reappear this
      // session; worst case it offers itself once more next login.
    }
  },

  hideDemoConversation: async (key: DemoKey) => {
    const current = get().hiddenDemoKeys;
    const next = withHiddenDemoKey(current, key);
    if (next === current) return;
    // Optimistic — the row leaves the sidebar on the click, not on the 200.
    set({ hiddenDemoKeys: next });
    try {
      // The whole list (a FLAT key: the shallow merge replaces it), plus the
      // legacy boolean when the original demo is in it — see
      // `hiddenDemoKeysPatch`.
      await preferencesApi.update(hiddenDemoKeysPatch(next));
    } catch {
      // Swallow, and deliberately do NOT roll back: «إخفاء» is a dismissal,
      // and a row springing back into the sidebar because a PATCH lost a race
      // reads as a bug. Worst case it returns next login.
    }
  },

  markPromoCodePopupSeen: async () => {
    if (get().promoCodePopupSeen) return;
    set({ promoCodePopupSeen: true });
    try {
      // FLAT key — `merge_preferences` is a SHALLOW merge, so nesting this
      // under a `promo: {…}` object would let this write clobber every sibling
      // preference another tab set ([[project_edu_popups]]).
      await preferencesApi.update({ promo_code_popup_seen: true });
    } catch {
      // Same contract as the tour flags: keep the local flag so the popup stays
      // shut this session; worst case it offers itself once more next login.
    }
  },

  markProfessionReaskDone: async () => {
    if (get().professionReaskDone) return;
    set({ professionReaskDone: true });
    try {
      // FLAT key — `merge_preferences` is a SHALLOW merge ([[project_edu_popups]]).
      await preferencesApi.update({ profession_reask_done: true });
    } catch {
      // Same contract as the flags above: keep the local flag so the question
      // stays shut this session; worst case it is asked once more next login.
    }
  },

  markIntroOfferBasicPromptShown: async (basicEndedAt: string) => {
    if (get().introOfferBasicPromptAt === basicEndedAt) return;
    // Written the moment the popup OPENS, not when it closes: a tab closed with
    // the dialog up has still shown it.
    set({ introOfferBasicPromptAt: basicEndedAt });
    try {
      // FLAT key — `merge_preferences` is a SHALLOW merge ([[project_edu_popups]]).
      await preferencesApi.update({ intro_offer_basic_prompt_at: basicEndedAt });
    } catch {
      // Same contract as the flags above: keep the local value so the popup
      // stays shut this session; worst case it offers itself once more next login.
    }
  },

  setPrivacyMasking: async (enabled: boolean) => {
    const previous = get().privacyMasking;
    if (previous === enabled) return;

    // Optimistic update
    set({ privacyMasking: enabled, isSaving: true, error: null });

    try {
      // Same JSONB /preferences endpoint as detail_level — payload key is
      // exactly `privacy_masking` (the backend phase reads this key).
      await preferencesApi.update({ privacy_masking: enabled });
      set({ isSaving: false });
    } catch (err) {
      // Rollback on failure
      const message =
        err instanceof ApiClientError
          ? err.message
          : "تعذر حفظ وضع السرية. حاول مرة أخرى.";
      set({ privacyMasking: previous, isSaving: false, error: message });
    }
  },
}));
