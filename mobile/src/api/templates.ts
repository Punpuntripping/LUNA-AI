import {
  TEMPLATE_SEARCH_MIN_CHARS,
  type CreateTemplateRequest,
  type TemplateListResponse,
  type UpdateTemplateRequest,
  type UserTemplate,
} from "@contracts";

import { apiFetch } from "./client";

// قوالبي — backend/app/api/templates.py (web `templatesApi`).

/** Newest-updated first; with a term of 3+ characters, BM25-ranked over title
 *  + content. A shorter term is dropped (the server answers it with a 400). */
export function listTemplates(q = ""): Promise<TemplateListResponse> {
  const term = q.trim();
  const suffix = term.length >= TEMPLATE_SEARCH_MIN_CHARS ? `?q=${encodeURIComponent(term)}` : "";
  return apiFetch<TemplateListResponse>(`/templates${suffix}`);
}

/** One قالب — a قالب عام resolves even when hidden (old drafts link to it). */
export function getTemplate(templateId: string): Promise<UserTemplate> {
  return apiFetch<UserTemplate>(`/templates/${encodeURIComponent(templateId)}`);
}

export function createTemplate(body: CreateTemplateRequest): Promise<UserTemplate> {
  return apiFetch<UserTemplate>("/templates", { method: "POST", body });
}

/** Autosave — a قالب عام answers 403 (the editor never sends one). */
export function updateTemplate(templateId: string, body: UpdateTemplateRequest): Promise<UserTemplate> {
  return apiFetch<UserTemplate>(`/templates/${encodeURIComponent(templateId)}`, { method: "PATCH", body });
}

/** 204. A قالب خاص is deleted; a قالب عام is hidden for this user only. */
export function deleteTemplate(templateId: string): Promise<void> {
  return apiFetch<void>(`/templates/${encodeURIComponent(templateId)}`, { method: "DELETE" });
}
