import type { Metadata } from "next";
import { SitePageShell } from "@/components/site/SitePageShell";
import { CommercialDisputesView } from "@/components/learn/CommercialDisputesView";
import { buildArticle } from "@/lib/seo/schema";
import { ogImageUrl } from "@/lib/seo/og";

const TITLE = "ريحان والمنازعات التجارية: للمحامي ورائد الأعمال، بالنظام والأحكام";
const DESCRIPTION =
  "محامٍ مختص بالمنازعات التجارية أو رائد أعمال؟ اكتب لريحان ما حدث في النزاع: خلاف مع شريك، أو دين ينكره عميل، أو حكم لم يُنفَّذ. يجيبك من نظام الشركات والأنظمة التجارية ومن أكثر من 19 ألف حكم من المحكمة التجارية، وكل نقطة بمصدرها.";
const URL = "https://rayhanai.com/learn/commercial-disputes";
const OG_IMAGE = ogImageUrl("ريحان والمنازعات التجارية");

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/learn/commercial-disputes" },
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    type: "article",
    url: "/learn/commercial-disputes",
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

// «ريحان والمنازعات التجارية» — the landing page of the corporate X campaign;
// every ad lands on its own anchor (see CommercialDisputesView's header).
// Indexable and in the sitemap's `static` section, but NOT in the
// «تعرّف على ريحان» menu: it is a campaign page. Public via the /learn
// AuthGuard prefix — no PUBLIC_PREFIXES entry needed.
// eslint-disable-next-line import/no-default-export
export default function CommercialDisputesPage() {
  const articleLd = buildArticle({
    title: TITLE,
    description: DESCRIPTION,
    url: URL,
    datePublished: "2026-12-19",
    dateModified: "2026-12-19",
  });

  return (
    <SitePageShell>
      <script
        type="application/ld+json"
        // eslint-disable-next-line react/no-danger
        dangerouslySetInnerHTML={{ __html: JSON.stringify(articleLd) }}
      />
      <CommercialDisputesView />
    </SitePageShell>
  );
}
