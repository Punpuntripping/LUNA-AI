import type { Metadata } from "next";
import { SitePageShell } from "@/components/site/SitePageShell";
import { DeepSearchView } from "@/components/learn/DeepSearchView";
import { buildArticle } from "@/lib/seo/schema";
import { ogImageUrl } from "@/lib/seo/og";

const TITLE = "البحث العميق في ريحان — يخطّط، يبحث، يفلتر، يكتب";
const DESCRIPTION =
  "كيف يعمل «البحث العميق» في ريحان: يبحث لسؤالك في خمسة مصادر رسمية — الأنظمة واللوائح، والأحكام القضائية، والتعاميم، ودليل الخدمات الحكومية، والمبادئ القضائية — ويُبقي منها ما يخدم سؤالك، ثم يكتب تحليلاً قانونياً كل نقطة فيه بمرجعها، بمثال حقيقي.";
const URL = "https://rayhanai.com/learn/deep-search";
const OG_IMAGE = ogImageUrl("البحث العميق في ريحان");

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/learn/deep-search" },
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    type: "article",
    url: "/learn/deep-search",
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

// «البحث العميق» — the deep-search explainer (replay → five sources → a real
// result → time + cost), listed under «عن ريحان» › «تعرّف على ريحان» beside
// «البحث الشامل» in site-nav.ts. Full content, indexable, listed in the
// sitemap's `static` section. Public via the /learn AuthGuard prefix.
// eslint-disable-next-line import/no-default-export
export default function DeepSearchLessonPage() {
  const articleLd = buildArticle({
    title: TITLE,
    description: DESCRIPTION,
    url: URL,
    datePublished: "2026-12-07",
    dateModified: "2026-12-07",
  });

  return (
    <SitePageShell>
      <script
        type="application/ld+json"
        // eslint-disable-next-line react/no-danger
        dangerouslySetInnerHTML={{ __html: JSON.stringify(articleLd) }}
      />
      <DeepSearchView />
    </SitePageShell>
  );
}
