import {
  parseRefusal,
  type CreateNoteRequest,
  type CreateReferenceRequest,
  type ExportDocumentRequest,
  type LibraryRefusal,
  type ReferenceSourceError,
  type ReferenceSourceResponse,
  type ShareArtifactRequest,
  type ShareArtifactResponse,
  type ShareDraftResponse,
  type UpdateWorkspaceItemRequest,
  type WorkspaceFeedback,
  type WorkspaceFileUrlResponse,
  type WorkspaceItem,
  type WorkspaceItemListResponse,
  type WorkspaceItemReferencesResponse,
} from "@contracts";

import { getAccessToken } from "@/auth/token-store";
import { API_PREFIX, API_URL } from "@/config/env";
import { useUpdateGate } from "@/stores/update-gate";

import { apiFetch, apiFetchBytes } from "./client";
import { appHeaders } from "./headers";

// Workspace items + references — backend/app/api/workspace.py.

/** Server cap is 200 per page; a conversation never gets near it. */
const WORKSPACE_LIMIT = 200;

export function listConversationWorkspace(conversationId: string): Promise<WorkspaceItemListResponse> {
  return apiFetch<WorkspaceItemListResponse>(
    `/conversations/${encodeURIComponent(conversationId)}/workspace?limit=${WORKSPACE_LIMIT}`,
  );
}

export function getWorkspaceItem(itemId: string): Promise<WorkspaceItem> {
  return apiFetch<WorkspaceItem>(`/workspace/${encodeURIComponent(itemId)}`);
}

/** Edit a note / agent_writing draft (the agent lock answers 409). */
export function updateWorkspaceItem(itemId: string, patch: UpdateWorkspaceItemRequest): Promise<WorkspaceItem> {
  return apiFetch<WorkspaceItem>(`/workspace/${encodeURIComponent(itemId)}`, { method: "PATCH", body: patch });
}

/** Soft delete (an `agent_search` loses its reference rows — no undo). */
export function deleteWorkspaceItem(itemId: string): Promise<{ success: boolean }> {
  return apiFetch<{ success: boolean }>(`/workspace/${encodeURIComponent(itemId)}`, { method: "DELETE" });
}

/** إخفاء / إظهار — `is_visible: false` keeps the item out of the agents'
 *  workspace context; it stays in the list (any kind). */
export function setWorkspaceVisibility(itemId: string, isVisible: boolean): Promise<WorkspaceItem> {
  return apiFetch<WorkspaceItem>(`/workspace/${encodeURIComponent(itemId)}/visibility`, {
    method: "PATCH",
    body: { is_visible: isVisible },
  });
}

/** «إضافة عنصر» → «ملاحظة». */
export function createNote(conversationId: string, body: CreateNoteRequest): Promise<WorkspaceItem> {
  return apiFetch<WorkspaceItem>(`/conversations/${encodeURIComponent(conversationId)}/workspace/notes`, {
    method: "POST",
    body,
  });
}

/** «إضافة عنصر» → «مراجع (قيد التطوير)» (web stub). */
export function createReferenceItem(conversationId: string, body: CreateReferenceRequest): Promise<WorkspaceItem> {
  return apiFetch<WorkspaceItem>(`/conversations/${encodeURIComponent(conversationId)}/workspace/references`, {
    method: "POST",
    body,
  });
}

/** Signed URL of an attachment's original file (404 once purged — Arabic detail). */
export function getWorkspaceFileUrl(itemId: string): Promise<WorkspaceFileUrlResponse> {
  return apiFetch<WorkspaceFileUrlResponse>(`/workspace/${encodeURIComponent(itemId)}/file`);
}

/** 👍/👎 on an agent output; `null` clears the rating. */
export function setWorkspaceFeedback(itemId: string, feedback: WorkspaceFeedback): Promise<WorkspaceItem> {
  return apiFetch<WorkspaceItem>(`/workspace/${encodeURIComponent(itemId)}/feedback`, {
    method: "PATCH",
    body: { feedback },
  });
}

/** Pre-fill for مشاركة / حفظ كمدونة (default السؤال + title). */
export function getShareDraft(itemId: string): Promise<ShareDraftResponse> {
  return apiFetch<ShareDraftResponse>(`/workspace/${encodeURIComponent(itemId)}/share-draft`);
}

/** Publish a snapshot behind an unguessable public URL (`blog_posts` row —
 *  it also lands in the user's مدوناتي). */
export function shareArtifact(itemId: string, body: ShareArtifactRequest): Promise<ShareArtifactResponse> {
  return apiFetch<ShareArtifactResponse>(`/workspace/${encodeURIComponent(itemId)}/share`, { method: "POST", body });
}

/** Server-rendered PDF / Word of the given markdown — the file bytes. A render
 *  can take a while on a long draft, hence the longer timeout. */
export function exportDocument(body: ExportDocumentRequest): Promise<Uint8Array> {
  return apiFetchBytes("/export", { method: "POST", body, timeoutMs: 90_000 });
}

/** The citation mesh of an `agent_search` item — FREE (no source bodies;
 *  `source_view` is always null here). `usedOnly` = only the cited ones.
 *  On a preview-locked item only the sources the visible part cites come
 *  back, and `hidden_count` says how many the hidden part cites. */
export function listReferences(itemId: string, opts: { usedOnly?: boolean } = {}): Promise<WorkspaceItemReferencesResponse> {
  const qs = opts.usedOnly ? "?used=true" : "";
  return apiFetch<WorkspaceItemReferencesResponse>(`/workspace/${encodeURIComponent(itemId)}/references${qs}`);
}

/**
 * Why a reveal produced no source, app side: the contracts' reasons plus
 * `paid_plan_required` — a 403 `PAID_PLAN_REQUIRED` (paid-only sources on a
 * free / marketing plan, owner 2026-11-25), told apart from a dead session.
 * The web maps every 403 to `unauthorized`; it never reaches the reveal on an
 * unpaid plan (no reference cards there).
 */
export type AppReferenceSourceError = ReferenceSourceError | "paid_plan_required";

/** A refusal and a 429 are ANSWERS (rendered as cards), not exceptions. */
export type ReferenceSourceResult =
  | { ok: true; data: ReferenceSourceResponse }
  | { ok: false; kind: "refusal"; refusal: LibraryRefusal }
  | { ok: false; kind: "error"; error: AppReferenceSourceError; status: number | null };

/** `{error: {code}}` of an error body (backend LunaHTTPException envelope). */
function errorCodeOf(body: unknown): string | null {
  if (!body || typeof body !== "object") return null;
  const error = (body as { error?: unknown }).error;
  if (!error || typeof error !== "object") return null;
  const code = (error as { code?: unknown }).code;
  return typeof code === "string" ? code : null;
}

/** A non-2xx reveal (402 aside) → its reason. Only the body's code makes a 403
 *  the paid-only gate; any other 401 / 403 is a dead session. */
export function revealErrorFor(status: number, code: string | null): AppReferenceSourceError {
  if (status === 403 && code === "PAID_PLAN_REQUIRED") return "paid_plan_required";
  if (status === 401 || status === 403) return "unauthorized";
  if (status === 404) return "not_found";
  if (status === 429) return "rate_limited";
  return "server";
}

/**
 * Reveal ONE reference's source — METERED. Call only from a user gesture
 * (opening the reader), never on mount / prefetch.
 *
 * Plain fetch, not `apiFetch`: a 401 here renders «انتهت جلستك» in the reader
 * instead of refreshing/ejecting mid-read (plan 05 §R2, web lib/api.ts).
 */
export async function getReferenceSource(itemId: string, n: number): Promise<ReferenceSourceResult> {
  const token = getAccessToken();
  if (!token) return { ok: false, kind: "error", error: "no_token", status: null };

  const { headers } = appHeaders();
  let res: Response;
  try {
    res = await fetch(`${API_URL}${API_PREFIX}/workspace/${encodeURIComponent(itemId)}/references/${n}/source`, {
      headers: { ...headers, Accept: "application/json", Authorization: `Bearer ${token}` },
    });
  } catch {
    return { ok: false, kind: "error", error: "network", status: null };
  }

  if (res.status === 402) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    return { ok: false, kind: "refusal", refusal: parseRefusal(body) };
  }

  if (!res.ok) {
    if (res.status === 426) useUpdateGate.getState().markUpdateRequired();
    let code: string | null = null;
    if (res.status === 403) {
      try {
        code = errorCodeOf(await res.json());
      } catch {
        code = null;
      }
    }
    return { ok: false, kind: "error", error: revealErrorFor(res.status, code), status: res.status };
  }

  try {
    return { ok: true, data: (await res.json()) as ReferenceSourceResponse };
  } catch {
    return { ok: false, kind: "error", error: "network", status: res.status };
  }
}
