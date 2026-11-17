// RevenueCat public SDK keys (plan 08 §4.1 P2). Public by design (`appl_…` /
// `goog_…` only identify the app to RevenueCat) — never a secret behind an
// EXPO_PUBLIC_ name. Expo inlines `process.env.EXPO_PUBLIC_*` at bundle time,
// so each is read with its full literal name. Set per EAS environment; the test
// key lives in the `development` environment only (eas.json can't blank it —
// EAS rejects an empty `env` value — so the `dev` gate below is the guard).
//
// The Test Store key (`test_…`) crashes RELEASE builds on purpose (research §F:
// "In release builds, the SDK crashes on purpose when it finds a Test Store API
// key"; React Native cannot opt out). So it is used only when `__DEV__`, and a
// `test_` key in a platform slot is refused outside `__DEV__`.

export const REVENUECAT_KEYS = {
  ios: process.env.EXPO_PUBLIC_REVENUECAT_IOS_KEY,
  android: process.env.EXPO_PUBLIC_REVENUECAT_ANDROID_KEY,
  test: process.env.EXPO_PUBLIC_REVENUECAT_TEST_KEY,
} as const;

export interface KeyInput {
  platform: "ios" | "android";
  /** `__DEV__` — a development build served by Metro. */
  dev: boolean;
  ios?: string;
  android?: string;
  test?: string;
}

export interface SelectedKey {
  apiKey: string;
  /** RevenueCat Test Store: simulated purchases, development only. */
  testStore: boolean;
}

const TEST_PREFIX = "test_";

/** The key to configure with, or null (purchases stay unavailable). */
export function selectRevenueCatKey(input: KeyInput): SelectedKey | null {
  const test = (input.test ?? "").trim();
  if (input.dev && test) return { apiKey: test, testStore: true };
  const key = ((input.platform === "ios" ? input.ios : input.android) ?? "").trim();
  if (!key) return null;
  const isTest = key.startsWith(TEST_PREFIX);
  if (isTest && !input.dev) return null;
  return { apiKey: key, testStore: isTest };
}
