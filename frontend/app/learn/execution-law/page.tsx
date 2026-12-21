import type { Metadata } from "next";
import { SitePageShell } from "@/components/site/SitePageShell";
import { ExecutionLawView } from "@/components/learn/ExecutionLawView";
import { buildArticle } from "@/lib/seo/schema";
import { ogImageUrl } from "@/lib/seo/og";

const TITLE = "نظام التنفيذ الجديد: ما الذي تغيّر؟ ست قواعد، النص القديم مقابل الجديد";
const DESCRIPTION =
  "نظام التنفيذ الجديد ولائحته التنفيذية نافذان منذ 28 أكتوبر 2026. المنع من السفر، ودخول مسكن المدين للحجز، والإعانات الحكومية، وتزاحم الحجوزات، والمبالغ اليسيرة، والضمان البنكي: النص القديم مقابل الجديد، وكل نص بمصدره الرسمي.";
const URL = "https://rayhanai.com/learn/execution-law";
const OG_IMAGE = ogImageUrl("نظام التنفيذ الجديد: ما الذي تغيّر؟");

export const metadata: Metadata = {
  title: TITLE,
  description: DESCRIPTION,
  alternates: { canonical: "/learn/execution-law" },
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    type: "article",
    url: "/learn/execution-law",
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

// «نظام التنفيذ الجديد: ما الذي تغيّر؟» — the landing page of the X
// campaign x2604t (the V16 «قبل / بعد» clips); every ad lands on an anchor
// (see ExecutionLawView's header). Indexable and in the sitemap's `static`
// section, but NOT in the «تعرّف على ريحان» menu: it is a campaign page.
// Public via the /learn AuthGuard prefix — no PUBLIC_PREFIXES entry needed.
// eslint-disable-next-line import/no-default-export
export default function ExecutionLawPage() {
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
      <ExecutionLawView />
    </SitePageShell>
  );
}
