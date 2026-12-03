import type { TemplateListResponse, TemplateScope, UserTemplate } from "@contracts";

import { TEMPLATES_COPY } from "./copy";

// Pure rules of «قوالبي» (web MyTemplatesGrid, CreateTemplateDialog,
// TemplateEditor, TemplateScopeBadge). No React — unit-tested under node.

/**
 * First readable line of a قالب, for the card preview (web `contentPreview`):
 * the stored body is markdown, so headings / bullets / emphasis come off;
 * whitespace collapses; over 220 characters it is cut with «…».
 */
export function templateContentPreview(md: string): string {
  const text = md
    .replace(/```[\s\S]*?```/g, " ") // fenced code
    .replace(/^\s{0,3}#{1,6}\s+/gm, "") // heading markers
    .replace(/^\s{0,3}[-*+]\s+/gm, "") // bullets
    .replace(/^\s{0,3}>\s?/gm, "") // block quotes
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1") // links / images → their text
    .replace(/[*_`~]/g, "")
    .replace(/\s+/g, " ")
    .trim();
  return text.length > 220 ? `${text.slice(0, 220)}…` : text;
}

/** The card title — «قالب بدون عنوان» when blank. */
export function templateCardTitle(title: string | null | undefined): string {
  return title?.trim() || TEMPLATES_COPY.untitled;
}

/** «قالب عام» / «قالب خاص» (web TemplateScopeBadge, long form). */
export function templateScopeLabel(scope: TemplateScope): string {
  return scope === "system" ? TEMPLATES_COPY.scopeSystem : TEMPLATES_COPY.scopeUser;
}

/** Card chips after «قالب»: the scope, then «من ريحان» for an agent-made قالب. */
export function templateCardBadges(t: Pick<UserTemplate, "scope" | "created_by">): string[] {
  const out = [templateScopeLabel(t.scope)];
  if (t.created_by === "agent") out.push(TEMPLATES_COPY.fromRayhan);
  return out;
}

export interface TemplateDeleteCopy {
  title: string;
  body: string;
  confirm: string;
  /** The card's delete control: screen-reader label. */
  a11y: string;
}

/**
 * The corner delete and its confirm (web MyTemplatesGrid): a قالب خاص is
 * deleted for good; a قالب عام is only removed from this user's قوالبي
 * (the backend hides it) — the copy says which.
 */
export function templateDeleteCopy(t: Pick<UserTemplate, "scope" | "title">): TemplateDeleteCopy {
  const title = templateCardTitle(t.title);
  if (t.scope === "system") {
    return {
      title: TEMPLATES_COPY.removeSystemTitle,
      body: TEMPLATES_COPY.removeSystemBody,
      confirm: TEMPLATES_COPY.removeSystemConfirm,
      a11y: `إزالة القالب العام «${title}» من قوالبك`,
    };
  }
  return {
    title: TEMPLATES_COPY.deleteTitle,
    body: TEMPLATES_COPY.deleteBody,
    confirm: TEMPLATES_COPY.deleteConfirm,
    a11y: `حذف القالب «${title}»`,
  };
}

/** The unfiltered list without one قالب (web useDeleteTemplate's splice). */
export function withoutTemplate(prev: TemplateListResponse | undefined, templateId: string): TemplateListResponse | undefined {
  return prev ? { templates: prev.templates.filter((t) => t.template_id !== templateId) } : prev;
}

/** «قالب جديد»: the trimmed title, or the web's «عنوان القالب مطلوب». */
export function validateNewTemplateTitle(raw: string): { ok: true; title: string } | { ok: false; error: string } {
  const title = raw.trim();
  return title ? { ok: true, title } : { ok: false, error: TEMPLATES_COPY.createTitleRequired };
}

/** What the editor allows (web TemplateEditor): a قالب عام is read-only —
 *  body and title locked, no autosave status, the «انسخ إلى قوالبي» bar. */
export interface TemplateEditorAccess {
  readOnly: boolean;
  showSystemBar: boolean;
  showSaveStatus: boolean;
}

export function templateEditorAccess(t: Pick<UserTemplate, "scope">): TemplateEditorAccess {
  const system = t.scope === "system";
  return { readOnly: system, showSystemBar: system, showSaveStatus: !system };
}

/** The editor's title is required (web `titleRequired`): blank → «العنوان مطلوب». */
export function isTemplateTitleMissing(title: string): boolean {
  return title.trim().length === 0;
}

/** «انسخ إلى قوالبي» — the private copy of a قالب عام (same title + body). */
export function systemCopyRequest(t: Pick<UserTemplate, "title" | "content_md">): { title: string; content_md: string } {
  return { title: t.title, content_md: t.content_md };
}

/** The «المصادر» links of a قالب عام: http(s) only, numbered from 1. */
export function templateSourceLinks(sources: readonly string[]): { n: number; url: string }[] {
  return sources.map((url, i) => ({ n: i + 1, url })).filter((s) => /^https?:\/\//i.test(s.url.trim()));
}
