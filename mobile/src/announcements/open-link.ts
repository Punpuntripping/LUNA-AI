import * as WebBrowser from "expo-web-browser";

import { openPaywall } from "@/purchases/open-paywall";

import { announcementLinkTarget } from "./logic";

/**
 * A message's link button, opened the way the app opens every site page (the
 * in-app browser, plan K3): an in-site path → rayhanai.com + path, an
 * `https://` URL as is. A link to the web checkout (/pricing, /pay…) never
 * opens the browser (P6): it opens the paywall when `paywallVisible`, else
 * nothing. Resolves once the browser is closed (iOS) or opened (Android), or
 * right after the paywall is pushed; never rejects.
 */
export async function openAnnouncementLink(linkUrl: string | null, paywallVisible: boolean): Promise<void> {
  const target = announcementLinkTarget(linkUrl, paywallVisible);
  if (!target) return;
  if (target.kind === "paywall") {
    openPaywall("pricing_link");
    return;
  }
  try {
    await WebBrowser.openBrowserAsync(target.url);
  } catch {
    // Already open / no browser — nothing to tell the user.
  }
}
