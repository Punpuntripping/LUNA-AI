import type { Metadata } from "next";
import { SitePageShell } from "@/components/site/SitePageShell";
import { LawyerCasesView } from "@/components/learn/LawyerCasesView";
import { buildArticle } from "@/lib/seo/schema";
import { ogImageUrl } from "@/lib/seo/og";

const TITLE = "ريحان في قضاياك: المادة التي تحسم، والسابقة التي تشبهها";
const DESCRIPTION =
  "شرط جزائي، أو قرض بلا عقد، أو طلب منع سفر، أو فسخ إيجار لعيب، أو نظام جديد يسأل عنه موكلك: ريحان يجيبك من الأنظمة واللوائح ومن أكثر من 37 ألف حكم قضائي، وكل نقطة في جوابه بمصدرها.";
const URL = "https://rayhanai.com/learn/lawyer-cases";
const OG_IMAGE = ogImageUrl("ريحان في قضاياك");

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/learn/lawyer-cases" },
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    type: "article",
    url: "/learn/lawyer-cases",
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

// «ريحان في قضاياك» — the landing page of the X campaign x2610w (the
// @wal_k9 look-alike ads); every ad lands on an anchor (see LawyerCasesView's
// header). Indexable and in the sitemap's `static` section, but NOT in the
// «تعرّف على ريحان» menu: it is a campaign page.
// Public via the /learn AuthGuard prefix — no PUBLIC_PREFIXES entry needed.
// eslint-disable-next-line import/no-default-export
export default function LawyerCasesPage() {
  const articleLd = buildArticle({
    title: TITLE,
    description: DESCRIPTION,
    url: URL,
    datePublished: "2026-12-21",
    dateModified: "2026-12-21",
  });

  return (
    <SitePageShell>
      <script
        type="application/ld+json"
        // eslint-disable-next-line react/no-danger
        dangerouslySetInnerHTML={{ __html: JSON.stringify(articleLd) }}
      />
      <LawyerCasesView />
    </SitePageShell>
  );
}
