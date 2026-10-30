import * as WebBrowser from "expo-web-browser";

import { openPaywall } from "@/purchases/open-paywall";

import { linkTarget } from "./links";

/** Opens an answer's http(s) link in the in-app browser. Anything else — a
 *  citation, another scheme, and the web checkout (P6, store rules) — never
 *  reaches the browser, whoever calls this. */
export function openExternal(href: string): void {
  const target = linkTarget(href);
  if (target.kind !== "external") return;
  WebBrowser.openBrowserAsync(target.url).catch(() => undefined);
}

/** A web-checkout link (/pricing, /pay…) in an answer, while purchase entry
 *  points are visible: the paywall instead (P6). Stable identity (render ctx). */
export function openCheckoutPaywall(): void {
  openPaywall("pricing_link");
}
