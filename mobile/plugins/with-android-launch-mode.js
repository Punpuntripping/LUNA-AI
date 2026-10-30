// Config plugin — Android MainActivity `launchMode` = `singleTop` (Phase 4b, plan 08 §4.1 P2).
//
// RevenueCat's React Native install guide: "New React Native projects set the main
// Activity's `launchMode` to `singleTask`, which can cancel purchases." The Play
// Billing purchase sheet runs in its own Activity; when the app comes back to the
// foreground a `singleTask` main Activity clears everything above it, so the sheet
// is torn down mid-purchase. RevenueCat requires `standard` or `singleTop`
// (agents_reports/phase4_iap_research_2026-10-28.md §G).
//
// `singleTop` (not `standard`) so a notification tap or a deep link that lands
// while MainActivity is already on top is still delivered to the running instance
// (`onNewIntent`) instead of stacking a second copy of the app.
//
// ⚠ Native change: needs a new dev build. QA on that build: a push tap opens the
// conversation (warm + cold start), and `rayhan://` / https links still open the
// app once, not twice (Expo's template default was `singleTask` for exactly that).

const { AndroidConfig, withAndroidManifest } = require("expo/config-plugins");

const LAUNCH_MODE = "singleTop";

module.exports = function withAndroidLaunchMode(config) {
  return withAndroidManifest(config, (cfg) => {
    const activity = AndroidConfig.Manifest.getMainActivityOrThrow(cfg.modResults);
    activity.$["android:launchMode"] = LAUNCH_MODE;
    return cfg;
  });
};
