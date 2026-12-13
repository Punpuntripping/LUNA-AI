"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  TAMARA_WIDGET_INLINE_TYPE,
  tamaraWidgetScript,
  type TamaraWidgetConfig,
} from "@/lib/tamara-widget";

const SCRIPT_ID = "tamara-widget-sdk";
/** Nothing painted by then (script blocked, Tamara down, wrong key) = our own
 *  text instead. The widget normally paints in well under 2 s. */
const RENDER_TIMEOUT_MS = 8000;

type TamaraWindow = Window & {
  tamaraWidgetConfig?: {
    lang: "ar" | "en";
    country: string;
    publicKey: string;
    style?: Record<string, string | number>;
  };
  TamaraWidgetV2?: { refresh?: () => void };
};

/**
 * Tamara's official "Single Checkout Page" widget (lib/tamara-widget.ts):
 * Tamara's logo + its approved copy, and a click opens Tamara's own popup with
 * the plans — the KSA widget guidelines' required pieces, rendered and kept
 * current by Tamara.
 *
 * The element is created imperatively inside a host React never re-renders:
 * Tamara's script owns its shadow tree. `fallback` shows until the widget has
 * actually painted, and stays if it never does — the box is never empty.
 */
export function TamaraWidget({
  config,
  amount,
  fallback,
}: {
  config: TamaraWidgetConfig;
  /** The yearly price, "DDDD.dd". */
  amount: string;
  fallback: ReactNode;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [painted, setPainted] = useState(false);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const w = window as TamaraWindow;
    w.tamaraWidgetConfig = {
      lang: "ar",
      country: "SA",
      publicKey: config.public_key,
      style: { fontSize: "14px" },
    };

    const el = document.createElement("tamara-widget");
    el.setAttribute("type", "tamara-summary");
    el.setAttribute("inline-type", TAMARA_WIDGET_INLINE_TYPE);
    el.setAttribute("amount", amount);
    // Block: an empty element is 0 px tall, so "has height" = "Tamara painted".
    el.style.display = "block";
    host.replaceChildren(el);

    let poll = 0;
    const stop = () => window.clearInterval(poll);
    poll = window.setInterval(() => {
      if (el.getBoundingClientRect().height > 0) {
        stop();
        setPainted(true);
      }
    }, 200);
    const giveUp = window.setTimeout(stop, RENDER_TIMEOUT_MS);

    if (!document.getElementById(SCRIPT_ID)) {
      const script = document.createElement("script");
      script.id = SCRIPT_ID;
      script.src = tamaraWidgetScript(config.sandbox);
      script.defer = true;
      script.addEventListener("error", stop);
      document.head.appendChild(script);
    } else {
      // Script already on the page (client-side navigation back to /pay):
      // an element inserted now upgrades by itself; refresh re-reads the config.
      w.TamaraWidgetV2?.refresh?.();
    }

    return () => {
      stop();
      window.clearTimeout(giveUp);
      host.replaceChildren();
    };
  }, [config.public_key, config.sandbox, amount]);

  // Once painted: the guidelines' container (§1.5.1 — rounded, white, 1px
  // border, ~16px padding). White in dark mode too: Tamara's copy is dark text
  // on its own white ground, so a dark card would swallow it.
  return (
    <div data-testid="tamara-widget">
      {!painted && fallback}
      <div
        className={painted ? "rounded-2xl border border-border bg-white px-4 py-3" : undefined}
        data-painted={painted ? "true" : "false"}
      >
        <div ref={hostRef} dir="rtl" />
      </div>
    </div>
  );
}
