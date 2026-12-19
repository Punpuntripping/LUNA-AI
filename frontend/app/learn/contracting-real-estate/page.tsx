import type { Metadata } from "next";
import { SitePageShell } from "@/components/site/SitePageShell";
import { ContractingRealEstateView } from "@/components/learn/ContractingRealEstateView";
import { buildArticle } from "@/lib/seo/schema";
import { ogImageUrl } from "@/lib/seo/og";

const TITLE = "ريحان والمقاولات والعقار: للمقاول ومن يبني بيته ومن اشترى عقاراً، بالنظام والأحكام";
const DESCRIPTION =
  "مقاول لديك خلاف مع مالك المشروع، أو تبني بيتك، أو اشتريت عقاراً أو أرضاً؟ اكتب لريحان ما حدث: مستحقات متأخرة، أو شهادة إشغال معلّقة، أو مطوّر أخّر التسليم. يجيبك من نظام المعاملات المدنية وأنظمة البلديات والبناء والعقار ومن أحكام المحكمة التجارية وديوان المظالم، وكل نقطة بمصدرها.";
const URL = "https://rayhanai.com/learn/contracting-real-estate";
const OG_IMAGE = ogImageUrl("ريحان والمقاولات والعقار");

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/learn/contracting-real-estate" },
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    type: "article",
    url: "/learn/contracting-real-estate",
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

// «ريحان والمقاولات والعقار» — the landing page of the contractors +
// real-estate X campaign; every ad lands on an anchor (see
// ContractingRealEstateView's header). Indexable and in the sitemap's `static`
// section, but NOT in the «تعرّف على ريحان» menu: it is a campaign page.
// Public via the /learn AuthGuard prefix — no PUBLIC_PREFIXES entry needed.
// eslint-disable-next-line import/no-default-export
export default function ContractingRealEstatePage() {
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
      <ContractingRealEstateView />
    </SitePageShell>
  );
}
