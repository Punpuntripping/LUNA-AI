"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Save, Loader2 } from "lucide-react";
import { ArtifactPreview } from "@/components/workspace/ArtifactPreview";
import { WorkspaceItemActionBar } from "@/components/workspace/WorkspaceItemActionBar";
import { appendReferencesForCopy } from "@/components/workspace/ReferencePanel";
import { useIsMobile } from "@/hooks/use-media-query";
import { cn } from "@/lib/utils";
import { registerPendingEdits } from "@/lib/pending-edits";
import { AR_DATE_LOCALE } from "@/lib/format/numerals";
import type { Reference, WorkspaceFeedback } from "@/types";

interface MarkdownDocEditorProps {
  /** Stable identity of the document being edited. Hosts should ALSO pass
   *  ``key={docId}`` so a doc switch remounts the editor. If it does change
   *  under a live instance, the old doc's queued edit is flushed to the old
   *  doc (via the ``onSave`` captured when it was typed) and local state is
   *  reset to the new doc. */
  docId: string;
  initialTitle: string;
  initialContent: string;
  /**
   * Called by the debounced autosave with only the changed fields. If the
   * returned promise rejects, the error is surfaced via ``onSaveError``; on
   * resolve the savedAt indicator updates and the dirty baseline advances.
   */
  onSave: (patch: SavePatch) => Promise<unknown>;
  /** ISO timestamp shown in the footer ("آخر تحديث"); ``null`` hides it. */
  updatedAt: string | null;
  /**
   * When true the footer's autosave status is not shown — for documents that
   * can never be saved here (e.g. a read-only system template), where
   * «التغييرات تُحفظ تلقائياً» would be false.
   */
  hideSaveStatus?: boolean;
  /** When true the body textarea is read-only and autosave is suspended. */
  readOnly?: boolean;
  /** When true the title input is read-only (independent of ``readOnly``). */
  titleReadOnly?: boolean;
  /** When true a blank title is flagged as required (opt-in; notes leave it off). */
  titleRequired?: boolean;
  /** Placeholder for the title input. */
  titlePlaceholder?: string;
  /** Placeholder for the body textarea. */
  bodyPlaceholder?: string;
  /** The host shows the title itself (a draft: the pane's header). */
  hideTitle?: boolean;
  /** Optional banner(s) rendered above the title bar (e.g. lock / conflict). */
  headerSlot?: ReactNode;
  /** Optional content appended below the body (e.g. the references panel + the
   *  AI disclaimer). Rendered inside the SAME scroll column in BOTH modes —
   *  preview (inside ``ArtifactPreview``'s viewport) and edit (under the
   *  textarea). Switching to «تحرير» must never make المراجع disappear. */
  footerSlot?: ReactNode;
  /**
   * Action-bar wiring. The معاينة/تحرير toggle + نسخ are always present; the
   * host opts into مشاركة / 👍👎 by passing these (agent outputs only).
   */
  onShare?: () => void;
  /**
   * When set, the action bar renders «حفظ كمدونة» (publishable agent outputs
   * only). Forwarded to ``WorkspaceItemActionBar.onSaveBlog``.
   */
  onSaveBlog?: () => void;
  feedback?: WorkspaceFeedback;
  onFeedback?: (next: WorkspaceFeedback) => void;
  feedbackPending?: boolean;
  /**
   * When set, ``[n]`` markers in the preview body become clickable and call
   * this with the citation number (agent_writing wires it to focus the
   * ReferencePanel). Omit for notes/templates — markers stay plain text.
   */
  onBodyCitationClick?: (n: number) => void;
  /**
   * References appended to the نسخ payload as a «المراجع» block (see
   * ``appendReferencesForCopy``). agent_writing passes its list so a copied
   * analysis keeps the titles its ``[n]`` markers point at; notes/templates
   * omit it and copy the body alone.
   */
  copyReferences?: Reference[];
  /**
   * When true the action bar renders the «PDF» export menu (PDF / Word),
   * exporting the live title + the same payload نسخ copies. agent_writing
   * only — notes/templates leave it off (plan: document_export_pdf_word.md).
   */
  exportable?: boolean;
  /**
   * Leave the action bar out on a phone: the writer's questions are open there
   * and need the room. Wider screens keep it.
   */
  hideActionBarOnPhone?: boolean;
  /**
   * Invoked when ``onSave`` rejects. Lets the host show its own banner
   * (e.g. a 409 conflict). The error is passed through untouched.
   */
  onSaveError?: (error: unknown) => void;
}

const AUTOSAVE_DELAY_MS = 800;

type SavePatch = { title?: string; content_md?: string };

/**
 * One autosave waiting out its debounce window, captured AT EDIT TIME.
 *
 * ``docId`` + ``save`` + ``onError`` are snapshotted together with the text,
 * so a flush can never pair one document's text with another document's id:
 * ``save`` is the host's ``onSave`` from the render the keystroke happened in,
 * i.e. bound to THAT document. Reading the current props at flush time is the
 * bug this replaces — switching A → B under one editor instance PATCHed B
 * with A's title and body (code review 2026-09-25, finding 1).
 */
interface PendingSave {
  docId: string;
  title: string;
  content: string;
  save: (patch: SavePatch) => Promise<unknown>;
  onError?: (error: unknown) => void;
}

/**
 * Generic markdown document editor: title input + edit/preview toggle + RTL
 * textarea + ArtifactPreview-based preview + debounced autosave footer.
 *
 * This is the shared core extracted from ``NoteEditor`` — it knows nothing
 * about workspace items or templates. All persistence flows through the
 * ``onSave`` prop, so the same component drives both ``note`` workspace items
 * (via ``useUpdateWorkspaceItem``) and user templates (via ``useUpdateTemplate``).
 */
export function MarkdownDocEditor({
  docId,
  initialTitle,
  initialContent,
  onSave,
  updatedAt,
  hideSaveStatus = false,
  readOnly = false,
  titleReadOnly = false,
  titleRequired = false,
  titlePlaceholder = "العنوان...",
  bodyPlaceholder = "اكتب المحتوى هنا...",
  hideTitle = false,
  headerSlot,
  footerSlot,
  onShare,
  onSaveBlog,
  feedback,
  onFeedback,
  feedbackPending,
  onBodyCitationClick,
  copyReferences,
  exportable = false,
  hideActionBarOnPhone = false,
  onSaveError,
}: MarkdownDocEditorProps) {
  const [title, setTitle] = useState(initialTitle);
  const [content, setContent] = useState(initialContent);
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  // Preview/edit toggle. Default: preview when there's existing content (so
  // opening an existing doc feels like a clean read), edit when it's empty
  // (so the user can start typing immediately).
  const initialMode: "edit" | "preview" =
    initialContent.trim().length > 0 ? "preview" : "edit";
  const [mode, setMode] = useState<"edit" | "preview">(initialMode);
  // What the server holds for ``docId`` (the dirty baseline). Tagged with the
  // doc it belongs to, so a save resolving after a switch can never advance
  // the NEXT doc's baseline.
  const lastSent = useRef<{ docId: string; title: string; content: string }>({
    docId,
    title: initialTitle,
    content: initialContent,
  });
  const pendingSave = useRef<PendingSave | null>(null);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** The save on its way: resolves to whether it landed. */
  const savingNow = useRef<Promise<boolean> | null>(null);
  // Monotonic save counter: only the newest save may move the baseline / UI.
  const saveSeq = useRef(0);
  // The doc this instance is showing; ``null`` while it is being torn down
  // (unmount, or the old doc during a docId switch). A save whose docId is not
  // this one touches no UI state.
  const activeDocId = useRef<string | null>(docId);
  const readOnlyRef = useRef(readOnly);
  readOnlyRef.current = readOnly;
  const bodyRef = useRef<HTMLTextAreaElement | null>(null);

  // Auto-grow the edit textarea to its full content height.
  //
  // The textarea is NOT its own scroller — it grows and the surrounding column
  // scrolls, so ``footerSlot`` (المراجع + the AI disclaimer) stays reachable
  // below it. A fixed height (the old ``min-h-[400px]``) left dead space in a
  // tall pane and nested a second scrollbar inside a long draft.
  //
  // ``useLayoutEffect``, not ``useEffect``: measuring after paint flashes the
  // collapsed one-row height for a frame every time the editor opens.
  useLayoutEffect(() => {
    const el = bodyRef.current;
    if (!el || mode !== "edit") return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [content, mode, docId]);

  // Identity reset — ONLY when the doc itself changes.
  //
  // This effect must NEVER key on ``initialTitle``/``initialContent``. Every
  // autosave writes the saved doc back into the query cache (`setQueryData` on
  // the detail key), which hands this component fresh prop values ~800 ms after
  // the user stops typing. Keyed on content, the reset then fired mid-session
  // and did two damaging things: it flipped ``mode`` back to "preview" — the
  // editor closing itself while you write — and it overwrote local state with
  // the server snapshot, dropping every keystroke typed during the round-trip.
  // It hit every تحرير surface (قوالب, notes, agent outputs) because they all
  // share this component.
  useEffect(() => {
    setTitle(initialTitle);
    setContent(initialContent);
    lastSent.current = { docId, title: initialTitle, content: initialContent };
    setSavedAt(null);
    setIsSaving(false);
    setMode(initialContent.trim().length > 0 ? "preview" : "edit");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docId]);

  // Adopt a change that came from OUTSIDE this editor — the agent writing into
  // an ``agent_writing`` item, or the same doc edited elsewhere. Two guards
  // keep it off the two cases that hurt:
  //   - ``initialX !== lastSent.current.X`` — the echo of our OWN save is equal
  //     to what we sent, so it is not an external change and is ignored;
  //   - ``x === lastSent.current.x`` — the user has no unsaved keystrokes, so
  //     adopting cannot lose anything they typed.
  useEffect(() => {
    if (
      initialTitle !== lastSent.current.title &&
      title === lastSent.current.title
    ) {
      lastSent.current.title = initialTitle;
      setTitle(initialTitle);
    }
    if (
      initialContent !== lastSent.current.content &&
      content === lastSent.current.content
    ) {
      const wasEmpty = content.trim().length === 0;
      lastSent.current.content = initialContent;
      setContent(initialContent);
      // The ONE mode change the wire is still allowed to make: a doc that was
      // empty when it opened (so it opened in "edit") and just received its
      // first content while the agent holds the lock should present as a
      // rendered read. It cannot interrupt anyone — the textarea is read-only
      // and there is nothing typed to lose.
      if (readOnly && wasEmpty && initialContent.trim().length > 0) {
        setMode("preview");
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialTitle, initialContent]);

  // Send the captured pending save. Everything it needs travels inside the
  // ``PendingSave`` — nothing is read from the current render's props.
  //
  // ``teardown`` = leaving the doc (unmount / docId switch): send right away,
  // never touch UI state.
  const flushPendingSave = useCallback((teardown = false) => {
    if (saveTimer.current !== null) {
      clearTimeout(saveTimer.current);
      saveTimer.current = null;
    }
    const pending = pendingSave.current;
    if (!pending) return;
    const isActive = () => activeDocId.current === pending.docId;
    // Agent holds the lock: keep the edit queued; the readOnly effect below
    // re-arms it the moment the lock clears (the old debounce effect had
    // ``readOnly`` in its deps for the same reason). On teardown it is dropped
    // — the server would 409 a write against a held lock anyway.
    if (readOnlyRef.current && !teardown) return;
    pendingSave.current = null;
    if (readOnlyRef.current) return;

    // Compare (and store) the TRIMMED title: that is what the server holds, so
    // the echo it sends back compares equal and the adoption effect above stays
    // quiet. Storing the raw input here made a trailing space read as an
    // external edit.
    const nextTitle = pending.title.trim();
    if (!nextTitle) return;
    const base =
      lastSent.current.docId === pending.docId ? lastSent.current : null;
    const titleChanged = !base || nextTitle !== base.title;
    const contentChanged = !base || pending.content !== base.content;
    if (!titleChanged && !contentChanged) return;

    const seq = ++saveSeq.current;
    const isLatest = () => seq === saveSeq.current;
    if (isActive()) setIsSaving(true);
    savingNow.current = pending
      .save({
        title: titleChanged ? nextTitle : undefined,
        content_md: contentChanged ? pending.content : undefined,
      })
      .then(() => {
        if (!isLatest()) return true;
        if (lastSent.current.docId === pending.docId) {
          lastSent.current = {
            docId: pending.docId,
            title: nextTitle,
            content: pending.content,
          };
        }
        if (isActive()) setSavedAt(Date.now());
        return true;
      })
      .catch((err: unknown) => {
        // A teardown flush that fails has no editor left to show a banner in.
        if (!isLatest() || !isActive()) return false;
        pending.onError?.(err);
        return false;
      })
      .finally(() => {
        if (!isLatest() || !isActive()) return;
        setIsSaving(false);
      });
  }, []);

  // Record an edit: capture the doc id + this render's save/error handlers
  // together with the text, then (re)arm the debounce.
  const scheduleSave = (nextTitle: string, nextContent: string) => {
    pendingSave.current = {
      docId,
      title: nextTitle,
      content: nextContent,
      save: onSave,
      onError: onSaveError,
    };
    if (saveTimer.current !== null) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(
      () => flushPendingSave(),
      AUTOSAVE_DELAY_MS,
    );
  };

  // Leaving a doc — unmount, or ``docId`` switching under a reused instance —
  // sends its queued edit to ITS OWN id immediately, instead of dropping it
  // (pane closed inside the 800 ms window) or leaking it into the next doc.
  // All effect cleanups run before any setup in a commit, so ``lastSent``
  // still holds the old doc's baseline when this fires.
  useEffect(() => {
    activeDocId.current = docId;
    return () => {
      activeDocId.current = null;
      flushPendingSave(true);
    };
  }, [docId, flushPendingSave]);

  // Lock released with an edit still queued → save it.
  useEffect(() => {
    if (readOnly || !pendingSave.current || saveTimer.current !== null) return;
    saveTimer.current = setTimeout(
      () => flushPendingSave(),
      AUTOSAVE_DELAY_MS,
    );
  }, [readOnly, flushPendingSave]);

  // A message about this document saves what is typed first (lib/pending-edits).
  // Compared with the server's copy rather than read off the queue, so an edit
  // whose autosave failed is tried again.
  const flushNow = useRef<() => Promise<boolean>>(async () => true);
  flushNow.current = async () => {
    if (readOnly) return true;
    await savingNow.current;
    const base = lastSent.current;
    if (content === base.content && (title.trim() === base.title || !title.trim())) return true;
    scheduleSave(title, content);
    flushPendingSave();
    return (await savingNow.current) ?? true;
  };
  useEffect(() => registerPendingEdits(docId, () => flushNow.current()), [docId]);

  const titleEditable = !titleReadOnly && !readOnly;
  const titleMissing = titleRequired && !title.trim();

  const isMobile = useIsMobile();
  const actionBar = hideActionBarOnPhone && isMobile ? null : (
    <WorkspaceItemActionBar
      floating
      // LIVE ``content`` (not the last saved body), so an edit copies at once.
      copyText={appendReferencesForCopy(content, copyReferences ?? [])}
      exportTitle={exportable ? title : undefined}
      mode={mode}
      onModeChange={setMode}
      editDisabled={readOnly}
      onShare={onShare}
      onSaveBlog={onSaveBlog}
      feedback={feedback}
      onFeedback={onFeedback}
      feedbackPending={feedbackPending}
    />
  );

  return (
    <div className="relative flex flex-1 flex-col min-h-0">
      {headerSlot}

      <div className={cn("border-b", hideTitle && "hidden")}>
      <div className="flex items-center gap-2 px-4 py-3">
        <input
          type="text"
          value={title}
          onChange={(e) => {
            setTitle(e.target.value);
            scheduleSave(e.target.value, content);
          }}
          readOnly={!titleEditable}
          dir="rtl"
          aria-invalid={titleMissing}
          className={cn(
            "flex-1 bg-transparent text-sm font-semibold focus:outline-none disabled:cursor-not-allowed read-only:cursor-default",
            titleMissing
              ? "text-destructive placeholder:text-destructive/60"
              : "text-foreground",
          )}
          placeholder={titlePlaceholder}
        />
      </div>
      {titleMissing && (
        <p className="px-4 pb-2 -mt-1 text-xs text-destructive">
          العنوان مطلوب
        </p>
      )}
      </div>

      {mode === "edit" ? (
        // ONE native scroll column holding the textarea AND the footer. A Radix
        // ScrollArea cannot host a filling child — its viewport wrapper is
        // ``display: table`` with auto height, so ``h-full`` on the textarea
        // computed to ``auto`` and it fell back to a fixed 400px box.
        <div
          className="flex-1 min-h-0 overflow-y-auto"
          // The textarea grows to its content now, so an empty note is a ~1-row
          // click target in a full-height pane — and an empty note is precisely
          // what ``initialMode`` opens in edit mode. Clicking the blank column
          // below it puts the caret at the end of the body, which is what the
          // old fixed-height box did by accident.
          //
          // ``e.target !== e.currentTarget`` keeps this to the column's OWN
          // blank area: clicks landing inside ``footerSlot`` (reference cards,
          // «عرض المصدر», the إحالات toggle) keep their own behaviour.
          onMouseDown={(e) => {
            if (readOnly || e.target !== e.currentTarget) return;
            const el = bodyRef.current;
            if (!el) return;
            e.preventDefault(); // no focus flicker, no stray selection
            el.focus();
            el.setSelectionRange(el.value.length, el.value.length);
          }}
        >
          <textarea
            ref={bodyRef}
            value={content}
            onChange={(e) => {
              setContent(e.target.value);
              scheduleSave(title, e.target.value);
            }}
            readOnly={readOnly}
            dir="rtl"
            rows={1}
            className="block w-full resize-none overflow-hidden border-0 bg-transparent p-4 text-sm leading-relaxed focus:outline-none read-only:cursor-default"
            placeholder={bodyPlaceholder}
          />
          {footerSlot ? <div className="px-4 pb-4">{footerSlot}</div> : null}
        </div>
      ) : (
        <ArtifactPreview
          content={content}
          hideToolbar
          onCitationClick={onBodyCitationClick}
          footer={footerSlot}
        />
      )}

      <div className="flex items-center justify-between border-t px-4 py-2 text-xs text-muted-foreground">
        <span>
          {hideSaveStatus ? null : isSaving ? (
            <span className="inline-flex items-center gap-1.5">
              <Loader2 className="h-3 w-3 animate-spin" />
              جارٍ الحفظ
            </span>
          ) : savedAt ? (
            <span className="inline-flex items-center gap-1.5">
              <Save className="h-3 w-3" />
              تم الحفظ تلقائياً
            </span>
          ) : (
            <span>التغييرات تُحفظ تلقائياً</span>
          )}
        </span>
        {updatedAt && (
          <span>
            آخر تحديث:{" "}
            {new Intl.DateTimeFormat(AR_DATE_LOCALE, {
              dateStyle: "medium",
              timeStyle: "short",
            }).format(new Date(updatedAt))}
          </span>
        )}
      </div>

      {/* Floating, draggable action bar overlaying the viewer. */}
      {actionBar}
    </div>
  );
}
