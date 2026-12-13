/**
 * Tamara's OFFICIAL widget on /pay's Tamara box (KSA widget guidelines — a
 * go-live checklist item: Tamara logo, its messaging, and a CTA that opens
 * Tamara's own popup). `.claude/plans/tamara_bnpl.md` § "Official widget".
 *
 * The server sends `tamara_widget` = { public_key, sandbox } with the checkout
 * session; the key is Tamara's PUBLIC widget key (issued to be embedded in the
 * browser) and only works with its own environment's script, so the script URL
 * follows `sandbox`.
 *
 * ⚠ The hosts below are also in `next.config.mjs`'s CSP (script/img/font/
 * connect). The CSP is BAKED AT BUILD TIME: a new Tamara host means a frontend
 * rebuild, and a missing one is a silently empty widget (the box then falls
 * back to its own text). Measured 2026-12-13: the widget loads only from these
 * CDNs; its bundled New Relic beacon (bam.nr-data.net) is blocked by omission
 * on purpose — the widget works without it.
 */

export interface TamaraWidgetConfig {
  public_key: string;
  sandbox: boolean;
}

export const TAMARA_WIDGET_SCRIPT = {
  live: "https://cdn.tamara.co/widget-v2/tamara-widget.js",
  sandbox: "https://cdn-sandbox.tamara.co/widget-v2/tamara-widget.js",
} as const;

/** Tamara's "Single Checkout Page" variant — the one its docs name for a
 *  checkout page on a single-checkout account (ours). */
export const TAMARA_WIDGET_INLINE_TYPE = "6";

export function tamaraWidgetScript(sandbox: boolean): string {
  return sandbox ? TAMARA_WIDGET_SCRIPT.sandbox : TAMARA_WIDGET_SCRIPT.live;
}

/** Halalas → the widget's `amount` attribute ("DDDD.dd", Latin digits).
 *  Null for anything that is not a positive whole number of halalas. */
export function tamaraWidgetAmount(halalas: number | null | undefined): string | null {
  if (typeof halalas !== "number" || !Number.isInteger(halalas) || halalas <= 0) return null;
  return (halalas / 100).toFixed(2);
}

/** A usable server config, or null (the box keeps its own badge + text). */
export function usableTamaraWidget(
  cfg: TamaraWidgetConfig | null | undefined,
): TamaraWidgetConfig | null {
  if (!cfg || typeof cfg.public_key !== "string" || !cfg.public_key.trim()) return null;
  return { public_key: cfg.public_key.trim(), sandbox: cfg.sandbox === true };
}
