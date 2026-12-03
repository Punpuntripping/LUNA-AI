import {
  appendReferencesForCopy,
  stripFileRefTags,
  stripMarkdownImages,
  type BlogPostPublic,
  type MyBlogItem,
  type MyBlogsResponse,
  type Reference,
} from "@contracts";

import { BLOG_SUBTYPE_LABEL, BLOGS_COPY } from "./copy";

// Pure rules of «مدوناتي» (web MyBlogsGrid, ImportBlogDialog, /blogs/[token],
// PublicAnswerView, BlogArticleView). No React — unit-tested under node.

/** The card's kind chip: «مدونة» (title mode) or «سؤال» (question mode). */
export function blogKindLabel(displayMode: MyBlogItem["display_mode"]): string {
  return displayMode === "title" ? BLOGS_COPY.kindArticle : BLOGS_COPY.kindQuestion;
}

/** The card title — «بدون عنوان» when blank. */
export function blogCardTitle(title: string | null | undefined): string {
  return title?.trim() || BLOGS_COPY.untitled;
}

/** The public page of a post (web `${origin}/blog/${token}`). */
export function publicBlogUrl(webOrigin: string, token: string): string {
  return `${webOrigin.replace(/\/+$/, "")}/blog/${encodeURIComponent(token)}`;
}

/** The post of مدوناتي a token maps to (owner metadata: «حذف» needs its id). */
export function findMyPost(list: MyBlogsResponse | undefined, token: string): MyBlogItem | undefined {
  return list?.posts.find((p) => p.token === token);
}

/** The unfiltered list without one post (web: after «حذف»). */
export function withoutPost(prev: MyBlogsResponse | undefined, postId: string): MyBlogsResponse | undefined {
  return prev ? { ...prev, posts: prev.posts.filter((p) => p.post_id !== postId) } : prev;
}

/** «إضافة»: the trimmed link, or «الصق رابط المدونة.» (the backend extracts
 *  the token itself and answers a bad link in Arabic). */
export function validateImportLink(raw: string): { ok: true; link: string } | { ok: false; error: string } {
  const link = raw.trim();
  return link ? { ok: true, link } : { ok: false, error: BLOGS_COPY.importRequired };
}

/** The import dialog's result line. */
export function importResultLine(alreadySaved: boolean): string {
  return alreadySaved ? BLOGS_COPY.importAlreadySaved : BLOGS_COPY.importSaved;
}

/** Kicker label of a snapshot's subtype (an unknown subtype shows as-is). */
export function blogSubtypeLabel(subtype: string | null | undefined): string | null {
  return subtype ? (BLOG_SUBTYPE_LABEL[subtype] ?? subtype) : null;
}

export interface BlogReading {
  mode: "question" | "title";
  /** Question mode: the «السؤال» card (only for a real question). */
  question: string | null;
  /** The heading; `null` = none shown. */
  heading: string | null;
  /** The heading is the centred hero with the subtype kicker above it. */
  hero: boolean;
  subtypeLabel: string | null;
  /** Title mode only: «ريحان · 30 يونيو 2026» comes from the date. */
  showByline: boolean;
  /** The body to render — file-ref tags dropped (the reader cannot open the
   *  author's files). */
  body: string;
  references: Reference[];
  /** نسخ / نسخ المقال: the body + «المراجع» lines (title mode: images off). */
  copyText: string;
  /** «نسخ المقال» (title mode) or «نسخ» (question mode). */
  copyLabel: string;
}

/**
 * The reading surface of a snapshot — web PublicAnswerView (question mode) and
 * BlogArticleView (title mode), rules copied:
 *  - question mode: the «السؤال» card only when there is a real question; the
 *    heading shows when there is something to show and it is not the question
 *    again; without a question the heading is a hero with the kicker;
 *  - title mode: always the hero (title, else the question) + kicker + byline;
 *    the copy drops the inline marketing images.
 */
export function blogReading(post: BlogPostPublic): BlogReading {
  const references = post.references ?? [];
  const body = stripFileRefTags(post.content_md ?? "");
  const subtypeLabel = blogSubtypeLabel(post.subtype);
  const questionText = (post.question_text ?? "").trim();
  const title = (post.title ?? "").trim();

  if (post.display_mode === "title") {
    return {
      mode: "title",
      question: null,
      heading: title || questionText || null,
      hero: true,
      subtypeLabel,
      showByline: true,
      body,
      references,
      copyText: appendReferencesForCopy(stripMarkdownImages(body), references),
      copyLabel: BLOGS_COPY.copyArticle,
    };
  }

  const hasQuestion = questionText.length > 0;
  const heading = title || questionText;
  const showHeading = heading.length > 0 && !(hasQuestion && !title);
  return {
    mode: "question",
    question: hasQuestion ? (post.question_text ?? "") : null,
    heading: showHeading ? heading : null,
    hero: !hasQuestion,
    subtypeLabel,
    showByline: false,
    body,
    references,
    copyText: appendReferencesForCopy(body, references),
    copyLabel: BLOGS_COPY.copyAnswer,
  };
}

/** «ريحان · 30 يونيو 2026» (date already formatted; "" → «ريحان»). */
export function blogByline(formattedDate: string): string {
  return formattedDate ? `${BLOGS_COPY.byline} · ${formattedDate}` : BLOGS_COPY.byline;
}
