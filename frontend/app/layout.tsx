import type { Metadata, Viewport } from "next";
import { Noto_Naskh_Arabic } from "next/font/google";
import localFont from "next/font/local";
import "./globals.css";
import { Providers } from "@/components/providers";
import { JsonLd } from "@/components/seo/JsonLd";
import { ServiceWorkerRegistrar } from "@/components/pwa/ServiceWorkerRegistrar";
import { buildOrganization, buildWebSite } from "@/lib/seo/schema";
import { APP_BAR_HEAD_SCRIPT } from "@/lib/app-stores";

const notoNaskhArabic = Noto_Naskh_Arabic({
  subsets: ["arabic"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-arabic",
  display: "swap",
});

// Arabic monospace "system voice" for the deep-search tracker (DeepSearchProgress
// + DeepSearchSummaryChip) — Tailwind `font-code`. Self-hosted: it is not on
// Google Fonts (OFL licence beside the files). `preload: false` because only the
// tracker uses it — the ~210 KB downloads on first use, not on every page.
const kawkabMono = localFont({
  src: [
    { path: "./fonts/kawkab-mono/KawkabMono-Regular.woff2", weight: "400", style: "normal" },
    { path: "./fonts/kawkab-mono/KawkabMono-Bold.woff2", weight: "700", style: "normal" },
  ],
  variable: "--font-code",
  display: "swap",
  preload: false,
});

export const metadata: Metadata = {
  metadataBase: new URL("https://rayhanai.com"),
  title: "ريحان - المساعد القانوني الذكي",
  description: "مساعد ذكاء اصطناعي للمحامين السعوديين",
  // Home-screen app on iOS (`.claude/plans/pwa_step1.md` §1B). `title` is the
  // label under the icon — without it iOS falls back to the full <title>.
  // `statusBarStyle: "default"` keeps the status bar opaque and tinted by
  // `themeColor` below; "black-translucent" would slide the page under it and
  // every top edge would need a safe-area inset.
  appleWebApp: {
    capable: true,
    title: "ريحان",
    statusBarStyle: "default",
  },
};

/**
 * Mobile browser-chrome control. These are the only levers a web app actually
 * has over the browser's own UI — everything else (hiding the address bar on
 * demand) requires either a user gesture or an installed PWA.
 *
 * - `themeColor` tints Chrome Android's address bar and the iOS status bar to
 *   the app canvas, so the browser chrome visually merges into the page.
 *   Values are --canvas from globals.css (light L1 / dark D6).
 * - `viewportFit: "cover"` lets the page paint under the notch; layouts that
 *   reach a screen edge must pair it with env(safe-area-inset-*).
 * - `interactiveWidget: "resizes-content"` makes the on-screen keyboard shrink
 *   the layout instead of floating over it — without this the composer is
 *   covered by the keyboard on Chrome Android.
 */
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  interactiveWidget: "resizes-content",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#F7F2EC" },
    { media: "(prefers-color-scheme: dark)", color: "#191714" },
  ],
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="ar" dir="rtl" suppressHydrationWarning>
      <head>
        {/* Pre-paint switch for the «تطبيق ريحان» top bar: sets data-app-os /
            data-app-bar on <html> before the body is parsed, so the static bar
            shows the right variant (or none) without a flash. Allowed by the
            CSP's script-src 'unsafe-inline'. See lib/app-stores.ts. */}
        <script dangerouslySetInnerHTML={{ __html: APP_BAR_HEAD_SCRIPT }} />
      </head>
      <body
        className={`${notoNaskhArabic.variable} ${kawkabMono.variable} font-sans antialiased`}
      >
        {/* Site-wide structured data — rendered once, brand + site identity. */}
        <JsonLd data={[buildOrganization(), buildWebSite()]} />
        <Providers>{children}</Providers>
        {/* Registers /sw.js (offline screen + push). Outside Providers — it
            needs no context and must not sit behind AuthGuard. Renders nothing. */}
        <ServiceWorkerRegistrar />
      </body>
    </html>
  );
}
