import type { Metadata } from "next";
import { SitePageShell } from "@/components/site/SitePageShell";
import { ComprehensiveSearchView } from "@/components/learn/ComprehensiveSearchView";
import { buildArticle } from "@/lib/seo/schema";
import { ogImageUrl } from "@/lib/seo/og";

const TITLE = "البحث الشامل في ريحان — من مستندات قضيتك إلى تقرير واحد";
const DESCRIPTION =
  "كيف يعمل «البحث الشامل» في ريحان: يستخرج من مستندات قضيتك «الخيوط» — الحجج التي تقوم عليها قضيتك، لك وعليك — ثم يجري لكل خيط بحثاً عميقاً في الأنظمة والأحكام والقرارات، ويجمع تقارير تلك الأبحاث في تقرير واحد متكامل، بمثال حقيقي من قرار لجنة ضريبية.";
const URL = "https://rayhanai.com/learn/comprehensive-search";
const OG_IMAGE = ogImageUrl("البحث الشامل في ريحان");

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/learn/comprehensive-search" },
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    type: "article",
    url: "/learn/comprehensive-search",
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

// «البحث الشامل» — the document-workflow explainer (الخيوط → البحث العميق →
// البحث الشامل, with the demo's real example), listed under «عن ريحان» › «تعرّف على ريحان» in
// site-nav.ts. Full content, indexable, listed in the sitemap's `static`
// section. Public via the /learn AuthGuard prefix — no PUBLIC_PREFIXES entry
// needed.
// eslint-disable-next-line import/no-default-export
export default function ComprehensiveSearchLessonPage() {
  const articleLd = buildArticle({
    title: TITLE,
    description: DESCRIPTION,
    url: URL,
    datePublished: "2026-11-28",
    dateModified: "2026-12-06",
  });

  return (
    <SitePageShell>
      <script
        type="application/ld+json"
        // eslint-disable-next-line react/no-danger
        dangerouslySetInnerHTML={{ __html: JSON.stringify(articleLd) }}
      />
      <ComprehensiveSearchView />
    </SitePageShell>
  );
}
