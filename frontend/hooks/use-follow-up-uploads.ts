"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ApiClientError, workspaceApi } from "@/lib/api";
import {
  runResumableUpload,
  type ImperativeUploadHandle,
} from "@/hooks/use-resumable-upload";
import { workspaceKeys } from "@/hooks/use-workspace";
import { fileKeys } from "@/hooks/use-files";
import { MAX_ATTACHMENT_FILES, attachmentBatchError } from "@/lib/attachment-limits";
import type { LibraryFilePick } from "@/types";

/**
 * Files attached to the document questions of ONE open «أسئلة المتابعة» sheet
 * (search_assessor_threads.md §15, D31).
 *
 * They go through the composer's own paths — `runResumableUpload` for a picked
 * file (same limits, same OCR page budget, same «الملفات» library) and
 * `workspaceApi.attachFromFile` for «من ملفاتي» — but live HERE, not in the
 * composer's `pendingFiles`: they ride the sheet's answer message and nothing
 * else, and the composer's own chips are never touched.
 *
 * An upload starts the moment the file is picked, so the user can move on to
 * the next question while it runs; the sheet only waits for it at the end.
 */

export type FollowUpFileStatus = "uploading" | "completed" | "failed";

export interface FollowUpFile {
  id: string;
  /** The document question it answers. */
  questionId: string;
  /** Display name (the library title for a «من ملفاتي» pick). */
  name: string;
  mimeType: string;
  size: number;
  status: FollowUpFileStatus;
  /** 0..1 — upload bytes; a library pick has no progress to show. */
  progress: number;
  /** `workspace_items.item_id` — what the answer and `attachment_ids` carry. */
  itemId: string | null;
  /** Arabic, when `status === "failed"`. */
  error: string | null;
  fromLibrary: boolean;
  libraryFileId: string | null;
}

/** Most files one document question takes (`QuestionAnswer.document_ids`). */
export const FOLLOW_UP_MAX_FILES_PER_QUESTION = 10;

function newFileId(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export interface FollowUpUploads {
  files: FollowUpFile[];
  /** Arabic refusal of the last pick (too many, wrong type, too large). */
  error: string | null;
  clearError: () => void;
  addUploads: (questionId: string, picked: File[]) => void;
  addLibraryPicks: (questionId: string, picks: LibraryFilePick[]) => void;
  /** Remove one chip; an upload still running is cancelled, a finished one deleted. */
  remove: (id: string) => void;
  /** Drop a skipped question's files (cancelled / deleted, as `remove`). */
  removeForQuestion: (questionId: string) => void;
}

export function useFollowUpUploads(conversationId: string): FollowUpUploads {
  const qc = useQueryClient();
  // The ref is the source of truth (callbacks of a running upload read and
  // write it without waiting for a render); the state mirrors it for the UI.
  const filesRef = useRef<FollowUpFile[]>([]);
  const [files, setFiles] = useState<FollowUpFile[]>([]);
  const [error, setError] = useState<string | null>(null);
  const handlesRef = useRef<Map<string, ImperativeUploadHandle>>(new Map());
  const mountedRef = useRef(true);

  const update = useCallback((fn: (prev: FollowUpFile[]) => FollowUpFile[]) => {
    filesRef.current = fn(filesRef.current);
    if (mountedRef.current) setFiles(filesRef.current);
  }, []);

  const patch = useCallback(
    (id: string, partial: Partial<FollowUpFile>) => {
      update((prev) => prev.map((f) => (f.id === id ? { ...f, ...partial } : f)));
    },
    [update],
  );

  // The sheet closed (✕, sent, conversation switch): stop what is still
  // uploading. A finished upload stays in the conversation (it may have just
  // been sent); one that was never sent is not read by OCR, which only reads
  // files a message carried.
  useEffect(() => {
    mountedRef.current = true;
    const handles = handlesRef.current;
    return () => {
      mountedRef.current = false;
      handles.forEach((h) => h.cancel());
      handles.clear();
    };
  }, []);

  /** Room left for `count` more files on this question, or the Arabic refusal. */
  const roomError = useCallback((questionId: string, count: number): string | null => {
    const held = filesRef.current;
    const onQuestion = held.filter((f) => f.questionId === questionId).length;
    if (onQuestion + count > FOLLOW_UP_MAX_FILES_PER_QUESTION) {
      return `الحد الأقصى ${FOLLOW_UP_MAX_FILES_PER_QUESTION} ملفات للسؤال الواحد`;
    }
    if (held.length + count > MAX_ATTACHMENT_FILES) {
      return `الحد الأقصى ${MAX_ATTACHMENT_FILES} ملفًا`;
    }
    return null;
  }, []);

  const addUploads = useCallback(
    (questionId: string, picked: File[]) => {
      if (picked.length === 0) return;
      const refusal = roomError(questionId, picked.length) ?? attachmentBatchError(picked);
      if (refusal) {
        setError(refusal);
        return;
      }
      setError(null);

      for (const file of picked) {
        const id = newFileId("fq-file");
        update((prev) => [
          ...prev,
          {
            id,
            questionId,
            name: file.name,
            mimeType: file.type,
            size: file.size,
            status: "uploading",
            progress: 0,
            itemId: null,
            error: null,
            fromLibrary: false,
            libraryFileId: null,
          },
        ]);

        const handle = runResumableUpload(
          { kind: "attachment", conversationId },
          file,
          qc,
          {
            onInitialized: (itemId) => patch(id, { itemId }),
            onProgress: (s) => {
              if (s.status === "uploading" || s.status === "finalizing") {
                patch(id, { progress: s.progress });
              }
            },
            onCompleted: (row) => {
              handlesRef.current.delete(id);
              const itemId =
                "item_id" in row
                  ? row.item_id
                  : (filesRef.current.find((f) => f.id === id)?.itemId ?? null);
              patch(id, { status: "completed", progress: 1, itemId });
            },
            onFailed: (message) => {
              handlesRef.current.delete(id);
              patch(id, { status: "failed", error: message });
            },
            onCancelled: () => {
              handlesRef.current.delete(id);
            },
          },
        );
        handlesRef.current.set(id, handle);
      }
    },
    [conversationId, qc, patch, update, roomError],
  );

  const addLibraryPicks = useCallback(
    (questionId: string, picks: LibraryFilePick[]) => {
      // A file already on this question is not attached twice.
      const held = new Set(
        filesRef.current
          .filter((f) => f.questionId === questionId && f.libraryFileId)
          .map((f) => f.libraryFileId as string),
      );
      const fresh = picks.filter((p) => !held.has(p.fileId));
      if (fresh.length === 0) return;
      const refusal = roomError(questionId, fresh.length);
      if (refusal) {
        setError(refusal);
        return;
      }
      setError(null);

      for (const pick of fresh) {
        const id = newFileId("fq-lib");
        const name = pick.title.trim() || (pick.filename ?? "").trim() || "ملف";
        update((prev) => [
          ...prev,
          {
            id,
            questionId,
            name,
            mimeType: pick.mimeType ?? "",
            size: 0,
            status: "uploading",
            progress: 0,
            itemId: null,
            error: null,
            fromLibrary: true,
            libraryFileId: pick.fileId,
          },
        ]);
        workspaceApi
          .attachFromFile(conversationId, pick.fileId)
          .then((row) => {
            patch(id, {
              status: "completed",
              progress: 1,
              itemId: row.item_id,
              name: (row.title ?? "").trim() || name,
            });
            void qc.invalidateQueries({
              queryKey: workspaceKeys.byConversation(conversationId),
            });
          })
          .catch((err) => {
            patch(id, {
              status: "failed",
              error: err instanceof ApiClientError ? err.message : "تعذّر إرفاق الملف",
            });
          });
      }
    },
    [conversationId, qc, patch, update, roomError],
  );

  /** A chip the user took back: a running upload is cancelled, a finished one
   *  deleted (as the composer does, 2026-12-10), so a file that never rode the
   *  answer is never read or used. A «من ملفاتي» pick is never deleted. */
  const discard = useCallback(
    (f: FollowUpFile) => {
      const handle = handlesRef.current.get(f.id);
      if (handle) {
        handlesRef.current.delete(f.id);
        handle.cancel();
        return;
      }
      if (f.fromLibrary || f.status !== "completed" || !f.itemId) return;
      workspaceApi
        .delete(f.itemId)
        .catch(() => undefined)
        .finally(() => {
          void qc.invalidateQueries({
            queryKey: workspaceKeys.byConversation(conversationId),
          });
          void qc.invalidateQueries({ queryKey: fileKeys.list() });
        });
    },
    [conversationId, qc],
  );

  const remove = useCallback(
    (id: string) => {
      const f = filesRef.current.find((x) => x.id === id);
      if (f) discard(f);
      update((prev) => prev.filter((x) => x.id !== id));
      setError(null);
    },
    [discard, update],
  );

  const removeForQuestion = useCallback(
    (questionId: string) => {
      for (const f of filesRef.current) {
        if (f.questionId === questionId) discard(f);
      }
      update((prev) => prev.filter((f) => f.questionId !== questionId));
      setError(null);
    },
    [discard, update],
  );

  const clearError = useCallback(() => setError(null), []);

  return { files, error, clearError, addUploads, addLibraryPicks, remove, removeForQuestion };
}
