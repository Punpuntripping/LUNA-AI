import type { Metadata } from "next";
import { SitePageShell } from "@/components/site/SitePageShell";
import { AppInstallGuide } from "@/components/install/AppInstallGuide";
import { DownloadQrTile } from "@/components/install/DownloadQrTile";
import { StoreBadges } from "@/components/install/StoreBadges";
import { JsonLd } from "@/components/seo/JsonLd";
import { ogImageUrl } from "@/lib/seo/og";
import { buildMobileApplication } from "@/lib/seo/schema";

const TITLE = "تطبيق ريحان — حمّله على آيفون وأندرويد";
const DESCRIPTION =
  "تطبيق ريحان متاح الآن على App Store وGoogle Play. حمّله على آيفون أو أندرويد وادخل بحسابك نفسه — محادثاتك وباقتك كما هي.";
const OG_IMAGE = ogImageUrl("ريحان على جوالك");

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/about_us/app" },
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    type: "website",
    url: "/about_us/app",
    siteName: "ريحان",
    locale: "ar_SA",
    images: [{ url: OG_IMAGE, width: 1200, height: 630, alt: TITLE }],
  },
  twitter: {
    card: "summary_large_image",
    title: TITLE,
    images: [OG_IMAGE],
  },
};

// «تطبيق ريحان» — the store apps first (both badges for everyone; the QR tile
// on desktop only, via the same pre-paint `data-app-os` switch as the top bar),
// then the older browser install guide (install_app_nudge.md §C) beneath.
// Static, no auth, indexable and listed in the sitemap's `static` section.
// The top bar is off here (`appBar={false}`): this page IS the bar's offer.
// It is also where `/download` sends desktops.
// eslint-disable-next-line import/no-default-export
export default function AppInstallPage() {
  return (
    <SitePageShell appBar={false}>
      <JsonLd data={buildMobileApplication()} />
      <main className="mx-auto flex w-full max-w-xl flex-col gap-10 px-4 py-12">
        <section
          aria-labelledby="app-page-heading"
          className="flex flex-col items-center gap-6 text-center"
        >
          <header className="flex flex-col gap-3">
            <h1 id="app-page-heading" className="text-3xl font-bold text-foreground">
              تطبيق ريحان
            </h1>
            <p className="text-base leading-relaxed text-muted-foreground">
              متاح الآن على آيفون وأندرويد — ادخل بحسابك نفسه وتجد محادثاتك
              وباقتك كما هي.
            </p>
          </header>

          <StoreBadges surface="app_page" size="lg" className="justify-center gap-3" />

          <DownloadQrTile size={160} className="app-os-other-only" />
        </section>

        <section aria-labelledby="install-steps-heading" className="flex flex-col gap-4">
          <h2 id="install-steps-heading" className="text-lg font-semibold text-foreground">
            أو ثبّته من المتصفح
          </h2>
          <AppInstallGuide />
        </section>
      </main>
    </SitePageShell>
  );
}
