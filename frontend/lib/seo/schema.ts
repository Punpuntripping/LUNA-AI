// Typed builder functions for schema.org JSON-LD objects. Each returns a plain
// serializable object (no classes, no dates) so it can be handed straight to
// `<JsonLd data={...} />`. Keep everything Arabic-first where user-visible.
//
// Reference: https://schema.org · Google structured-data docs. The paywall
// fragment (`buildPaywallFragment`) is spread into Article / Legislation to
// mark server-truncated gated bodies as `isAccessibleForFree: false` — the
// approved, non-cloaking way to gate content that still ranks (Phase 1+).

import { APP_STORE_URL, GOOGLE_PLAY_URL } from "@/lib/app-stores";

/** A serializable JSON-LD node. */
export type JsonLdObject = Record<string, unknown>;

const SITE_URL = "https://rayhanai.com";
const ORG_NAME = "ريحان";
const ORG_ALT_NAME = "Rayhan";
const LOGO_URL = `${SITE_URL}/icon.png`;

/** Publisher/brand entity — rendered once site-wide from the root layout. */
export function buildOrganization(): JsonLdObject {
  return {
    "@context": "https://schema.org",
    "@type": "Organization",
    "@id": `${SITE_URL}/#organization`,
    name: ORG_NAME,
    alternateName: ORG_ALT_NAME,
    url: SITE_URL,
    logo: {
      "@type": "ImageObject",
      url: LOGO_URL,
    },
    description:
      "المساعد القانوني الذكي للأنظمة السعودية — بحث موثّق في الأنظمة والأحكام القضائية والتعاميم التنظيمية.",
    // The brand's own store listings (lib/app-stores.ts).
    sameAs: [APP_STORE_URL, GOOGLE_PLAY_URL],
  };
}

/**
 * The store apps — rendered on `/about_us/app`. Free to download, hence the
 * zero-price Offer.
 *
 * ⚠ NO `aggregateRating` / `review`. We have none to cite, and inventing them
 * is the one thing Google's structured-data policy penalises outright. Without
 * them the node earns no rich result, which is fine: it still names the app,
 * its platforms and its listings.
 */
export function buildMobileApplication(): JsonLdObject {
  return {
    "@context": "https://schema.org",
    "@type": "MobileApplication",
    name: "ريحان - المساعد القانوني الذكي",
    operatingSystem: "iOS, Android",
    applicationCategory: "BusinessApplication",
    inLanguage: "ar",
    installUrl: [APP_STORE_URL, GOOGLE_PLAY_URL],
    sameAs: [APP_STORE_URL, GOOGLE_PLAY_URL],
    offers: {
      "@type": "Offer",
      price: "0",
      priceCurrency: "SAR",
    },
    publisher: { "@id": `${SITE_URL}/#organization` },
  };
}

/** WebSite entity — enables sitelinks + names the brand. Site-wide. */
export function buildWebSite(): JsonLdObject {
  return {
    "@context": "https://schema.org",
    "@type": "WebSite",
    "@id": `${SITE_URL}/#website`,
    name: ORG_NAME,
    alternateName: ORG_ALT_NAME,
    url: SITE_URL,
    inLanguage: "ar",
    publisher: { "@id": `${SITE_URL}/#organization` },
  };
}

export interface ArticleInput {
  title: string;
  description: string;
  url: string;
  /**
   * The item's OWN publication date, ISO-8601.
   *
   * ⚠ NEVER pass `new Date().toISOString()`. A render-time stamp is not a
   * content date: it churns on every ISR revalidation, tells Google the page
   * was published this second on every crawl, and makes two anonymous renders
   * of the same URL differ byte-for-byte — which is the difference between a
   * cacheable document and one the edge must treat as dynamic.
   *
   * Optional because most library wings carry no real date in their payload
   * yet (only judgments ship `date_gregorian`). Omitting the field loses a
   * recommended-but-optional Article signal; fabricating it is a lie Google
   * can check against its own crawl history.
   */
  datePublished?: string;
  dateModified?: string;
  /** Optional hero/OG image absolute URL. */
  image?: string;
}

/** Article node for blog posts and (later) long-form library pages. */
export function buildArticle(input: ArticleInput): JsonLdObject {
  const article: JsonLdObject = {
    "@context": "https://schema.org",
    "@type": "Article",
    headline: input.title,
    description: input.description,
    inLanguage: "ar",
    mainEntityOfPage: { "@type": "WebPage", "@id": input.url },
    url: input.url,
    author: { "@id": `${SITE_URL}/#organization` },
    publisher: { "@id": `${SITE_URL}/#organization` },
  };
  // Emitted only when a real date exists — the keys are absent, not null. A
  // `null` in JSON-LD is a validation error; a missing optional field is not.
  if (input.datePublished) {
    article.datePublished = input.datePublished;
    article.dateModified = input.dateModified ?? input.datePublished;
  } else if (input.dateModified) {
    article.dateModified = input.dateModified;
  }
  if (input.image) {
    article.image = input.image;
  }
  return article;
}

export interface BreadcrumbItem {
  name: string;
  /** Absolute or site-relative URL of the crumb. */
  url: string;
}

/** Breadcrumb trail — every library/hub page gets one for rich results. */
export function buildBreadcrumbList(items: BreadcrumbItem[]): JsonLdObject {
  return {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: items.map((item, index) => ({
      "@type": "ListItem",
      position: index + 1,
      name: item.name,
      item: item.url.startsWith("http") ? item.url : `${SITE_URL}${item.url}`,
    })),
  };
}

export interface FaqQa {
  question: string;
  answer: string;
}

/** FAQPage node — reg/مادة/form pages carry 4–6 Q&As. */
export function buildFaqPage(qas: FaqQa[]): JsonLdObject {
  return {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    inLanguage: "ar",
    mainEntity: qas.map((qa) => ({
      "@type": "Question",
      name: qa.question,
      acceptedAnswer: {
        "@type": "Answer",
        text: qa.answer,
      },
    })),
  };
}

export interface LegislationInput {
  name: string;
  /** Official identifier (رقم المرسوم / decree number). */
  legislationIdentifier?: string;
  /** ISO date the legislation was enacted/issued. */
  legislationDate?: string;
  url: string;
  description?: string;
}

/** Legislation node — the /regulations/{slug} document pages. */
export function buildLegislation(input: LegislationInput): JsonLdObject {
  const legislation: JsonLdObject = {
    "@context": "https://schema.org",
    "@type": "Legislation",
    inLanguage: "ar",
    name: input.name,
    url: input.url,
    mainEntityOfPage: { "@type": "WebPage", "@id": input.url },
    publisher: { "@id": `${SITE_URL}/#organization` },
  };
  if (input.legislationIdentifier)
    legislation.legislationIdentifier = input.legislationIdentifier;
  if (input.legislationDate)
    legislation.legislationDate = input.legislationDate;
  if (input.description) legislation.description = input.description;
  return legislation;
}

/**
 * Paywall fragment to SPREAD into an Article / Legislation node when the body
 * is server-truncated for anon users. `cssSelector` targets the gated DOM
 * region. This is Google's sanctioned subscription-content markup — the same
 * page renders for users and Googlebot (no cloaking), the gate is honest.
 *
 *   { ...buildArticle(...), ...buildPaywallFragment(".gated-body") }
 */
export function buildPaywallFragment(cssSelector: string): JsonLdObject {
  return {
    isAccessibleForFree: false,
    hasPart: {
      "@type": "WebPageElement",
      isAccessibleForFree: false,
      cssSelector,
    },
  };
}
