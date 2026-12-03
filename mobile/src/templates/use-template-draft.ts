import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import type { UserTemplate } from "@contracts";

import { errorMessage } from "@/api/errors";
import { updateTemplate } from "@/api/templates";
import { AUTOSAVE_DELAY_MS, initialViewMode, shouldAdoptServer, type ViewMode } from "@/components/artifact/action-bar";
import { notePatch, type NoteBaseline } from "@/components/workspace/workspace-model";
import { showToast } from "@/stores/toast";

import { templateKeys } from "./keys";

export interface TemplateDraft {
  title: string;
  setTitle: (next: string) => void;
  content: string;
  setContent: (next: string) => void;
  mode: ViewMode;
  setMode: (mode: ViewMode) => void;
  saving: boolean;
  savedAt: number | null;
}

/**
 * A قالب under edit — the web TemplateEditor → MarkdownDocEditor rules (the
 * same ones `useNoteDraft` follows for notes): opens in معاينة when it has a
 * body, تحرير when empty; 800 ms debounced autosave of the changed fields
 * (title sent trimmed, a blank title waits); flushed at once when the editor
 * is left; a change from elsewhere is adopted only when nothing local is
 * unsaved. `readOnly` (a قالب عام) never saves anything — the server 403s it.
 *
 * Mount once per template (the host is keyed by `template_id`).
 */
export function useTemplateDraft(template: UserTemplate, readOnly: boolean): TemplateDraft {
  const qc = useQueryClient();
  const templateId = template.template_id;
  const serverTitle = template.title;
  const serverContent = template.content_md ?? "";

  const [title, setTitleState] = useState(serverTitle);
  const [content, setContentState] = useState(serverContent);
  const [mode, setMode] = useState<ViewMode>(() => initialViewMode(serverContent));
  const [saving, setSaving] = useState(false);
  const [savedAt, setSavedAt] = useState<number | null>(null);

  const lastSent = useRef<NoteBaseline>({ title: serverTitle, content: serverContent });
  const local = useRef<NoteBaseline>({ title: serverTitle, content: serverContent });
  const pending = useRef<NoteBaseline | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const seq = useRef(0);
  const alive = useRef(true);
  const readOnlyRef = useRef(readOnly);

  const flush = useCallback(() => {
    if (timer.current !== null) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    const next = pending.current;
    pending.current = null;
    if (next === null || readOnlyRef.current) return;
    const patch = notePatch(lastSent.current, next.title, next.content);
    if (!patch) return;

    const sentTitle = next.title.trim();
    const mine = ++seq.current;
    const latest = () => mine === seq.current;
    if (alive.current) setSaving(true);
    updateTemplate(templateId, patch)
      .then((updated) => {
        if (!latest()) return;
        lastSent.current = { title: sentTitle, content: next.content };
        qc.setQueryData(templateKeys.detail(updated.template_id), updated);
        void qc.invalidateQueries({ queryKey: templateKeys.lists() });
        if (alive.current) setSavedAt(Date.now());
      })
      .catch((err: unknown) => {
        if (latest() && alive.current) showToast(errorMessage(err));
      })
      .finally(() => {
        if (latest() && alive.current) setSaving(false);
      });
  }, [templateId, qc]);

  const arm = useCallback(() => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = setTimeout(flush, AUTOSAVE_DELAY_MS);
  }, [flush]);

  const setTitle = useCallback(
    (next: string) => {
      if (readOnlyRef.current) return;
      setTitleState(next);
      local.current = { ...local.current, title: next };
      pending.current = { ...local.current };
      arm();
    },
    [arm],
  );

  const setContent = useCallback(
    (next: string) => {
      if (readOnlyRef.current) return;
      setContentState(next);
      local.current = { ...local.current, content: next };
      pending.current = { ...local.current };
      arm();
    },
    [arm],
  );

  useEffect(() => {
    readOnlyRef.current = readOnly;
  }, [readOnly]);

  // Leaving the editor sends its queued edit right away.
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      flush();
    };
  }, [flush]);

  // Adopt outside changes per field (the echo of our own save compares equal).
  useEffect(() => {
    if (shouldAdoptServer(serverTitle, local.current.title.trim(), lastSent.current.title) && pending.current === null) {
      lastSent.current = { ...lastSent.current, title: serverTitle };
      local.current = { ...local.current, title: serverTitle };
      setTitleState(serverTitle);
    }
  }, [serverTitle]);
  useEffect(() => {
    if (shouldAdoptServer(serverContent, local.current.content, lastSent.current.content) && pending.current === null) {
      lastSent.current = { ...lastSent.current, content: serverContent };
      local.current = { ...local.current, content: serverContent };
      setContentState(serverContent);
    }
  }, [serverContent]);

  return { title, setTitle, content, setContent, mode, setMode, saving, savedAt };
}
