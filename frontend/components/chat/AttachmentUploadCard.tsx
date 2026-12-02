"use client";

import { useEffect, useState } from "react";
import { FileText, X, Check, AlertCircle, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { generatePdfThumbnail } from "@/lib/pdf-thumbnail";
import { formatRanges, type OcrFilePreview } from "@/lib/ocr-budget";
import type { PendingFile } from "@/types";

interface AttachmentUploadCardProps {
  file: PendingFile;
  onRemove: (id: string) => void;
  /** How many of this PDF's pages the reading allowance covers (shown only when not all). */
  ocrPreview?: OcrFilePreview;
  className?: string;
}

function isImageType(mimeType: string): boolean {
  return mimeType.startsWith("image/");
}

function isPdfType(mimeType: string): boolean {
  return mimeType === "application/pdf";
}

function getFileExtension(name: string): string {
  const ext = name.split(".").pop()?.toUpperCase();
  return ext || "FILE";
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * Per-file preview card shown inside the chat input while an attachment
 * is being uploaded. Mirrors the existing FilePreview card shape (so the
 * layout doesn't jump when an upload completes) but layers a progress
 * bar + cancel/retry affordances on top.
 */
export function AttachmentUploadCard({
  file,
  onRemove,
  ocrPreview,
  className,
}: AttachmentUploadCardProps) {
  const partialRead =
    ocrPreview && ocrPreview.pages.length < ocrPreview.totalPages ? ocrPreview : null;
  // Free plan: the file is longer than the pages it may yield in all.
  const overCap =
    partialRead !== null &&
    partialRead.maxFilePages !== null &&
    partialRead.totalPages > partialRead.maxFilePages;
  const isUploading =
    file.uploadStatus === "queued" || file.uploadStatus === "uploading";
  const isCompleted = file.uploadStatus === "completed";
  const isFailed = file.uploadStatus === "failed";
  const progressPct = Math.round((file.uploadProgress || 0) * 100);

  // PDF preview: lazy-load pdfjs-dist + render page 1 to a data URL the moment
  // the card mounts. Runs once per file via the [file.file] dep. Null result
  // (encrypted PDF / render error) falls through to the FileText icon.
  const [pdfThumb, setPdfThumb] = useState<string | null>(null);
  // A file picked from «الملفات» has no bytes in the browser: no thumbnail.
  const fromLibrary = !!file.fromLibrary;
  useEffect(() => {
    if (fromLibrary || !isPdfType(file.mimeType)) return;
    let cancelled = false;
    generatePdfThumbnail(file.file).then((url) => {
      if (!cancelled) setPdfThumb(url);
    });
    return () => {
      cancelled = true;
    };
  }, [file.file, file.mimeType, fromLibrary]);

  const hasVisualPreview =
    (isImageType(file.mimeType) && !!file.previewUrl) ||
    (isPdfType(file.mimeType) && !!pdfThumb);
  const previewSrc = pdfThumb ?? file.previewUrl;

  return (
    <div
      dir="rtl"
      className={cn(
        "relative flex-shrink-0 w-40 rounded-xl border bg-muted/30 overflow-hidden group",
        isFailed && "border-destructive/40",
        isCompleted && "border-success-fg/30",
        className,
      )}
    >
      {/* Top-start remove / cancel button. While uploading this also
          triggers the tus abort via the parent — onRemove is wired to
          both pull from the store AND call upload.cancel(). */}
      <button
        type="button"
        onClick={() => onRemove(file.id)}
        className="absolute top-1.5 start-1.5 z-10 flex h-5 w-5 items-center justify-center rounded-full bg-foreground/80 text-background hover:bg-foreground transition-colors"
        aria-label={
          fromLibrary ? "إزالة من الرسالة" : isUploading ? "إلغاء الرفع" : "حذف الملف"
        }
      >
        <X className="h-3 w-3" />
      </button>

      {/* Status badge — top-end corner. */}
      {isCompleted && (
        <div className="absolute top-1.5 end-1.5 z-10 flex h-5 w-5 items-center justify-center rounded-full bg-success-fg text-success">
          <Check className="h-3 w-3" />
        </div>
      )}
      {isFailed && (
        <div className="absolute top-1.5 end-1.5 z-10 flex h-5 w-5 items-center justify-center rounded-full bg-destructive text-destructive-foreground">
          <AlertCircle className="h-3 w-3" />
        </div>
      )}

      {/* Visual area — image thumbnail, PDF first-page render, or icon. */}
      {hasVisualPreview && previewSrc ? (
        <div className="h-20 w-full relative bg-muted/40">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={previewSrc}
            alt={file.name}
            className={cn(
              "w-full h-full",
              // PDF thumbs are tall (A4 portrait) → `contain` so the page
              // fits without cropping; photos use `cover` so the thumbnail
              // strip stays full-bleed.
              isPdfType(file.mimeType) ? "object-contain" : "object-cover",
              isUploading && "opacity-60",
            )}
          />
          {isUploading && (
            <div className="absolute inset-0 flex items-center justify-center">
              <Loader2 className="h-5 w-5 animate-spin text-foreground/80" />
            </div>
          )}
        </div>
      ) : (
        <div className="h-20 w-full flex items-center justify-center">
          {isUploading ||
          (isPdfType(file.mimeType) && pdfThumb === null && !isFailed && !fromLibrary) ? (
            <Loader2 className="h-7 w-7 animate-spin text-muted-foreground" />
          ) : (
            <FileText
              className={cn(
                "h-8 w-8",
                isFailed
                  ? "text-destructive/60"
                  : "text-muted-foreground/50",
              )}
            />
          )}
        </div>
      )}

      {/* Info strip: filename + size + status line. */}
      <div className="px-2.5 py-1.5 border-t bg-background/50 space-y-1">
        <p className="text-xs text-foreground truncate font-medium">
          {file.displayName ?? file.name}
        </p>

        {isUploading && fromLibrary && (
          <p className="text-xs text-muted-foreground">جارٍ الإرفاق…</p>
        )}

        {isUploading && !fromLibrary && (
          <>
            {/* Progress bar — width tracks uploadProgress 0..1. */}
            <div className="h-1 w-full overflow-hidden rounded-full bg-muted">
              <div
                className="h-full bg-primary transition-all duration-200"
                style={{ width: `${progressPct}%` }}
              />
            </div>
            <p className="text-xs text-muted-foreground tabular-nums">
              {progressPct}% · {formatBytes(file.size)}
            </p>
          </>
        )}

        {isCompleted && (
          <span className="inline-block rounded bg-muted px-1.5 py-0.5 text-xs font-medium text-muted-foreground">
            {getFileExtension(file.name)} ·{" "}
            {fromLibrary ? "من الملفات" : formatBytes(file.size)}
          </span>
        )}

        {isFailed && (
          <p className="text-xs text-destructive">
            {file.errorMessage ?? "فشل الرفع"}
          </p>
        )}

        {/* Previews exist for PDFs only. Pages past the OCR budget are read
            from the PDF's own text layer, free (OCR_TEXT_LAYER_OVERFLOW_ENABLED,
            2026-11-23) — so a PDF is never left unread for want of pages.
            The free plan caps a file at maxFilePages in all (2026-12-01). */}
        {partialRead && !isFailed && (
          <p
            className="text-xs text-warning-fg tabular-nums"
            title={
              overCap
                ? `في الخطة المجانية نستخرج من الملف الواحد ${partialRead.maxFilePages} صفحات على الأكثر، من أوله ووسطه وآخره${partialRead.pages.length > 0 ? `: ${partialRead.pages.length} بـOCR حسب رصيدك والبقية من طبقة النص المخزّنة في الملف` : " من طبقة النص المخزّنة في الملف"}، ولن تُستخرج باقي صفحاته. قد تكون الأرقام والتواريخ المستخرجة من طبقة النص غير دقيقة.`
                : partialRead.pages.length > 0
                ? `الصفحات التي سنستخرجها بـOCR حسب رصيدك: ${formatRanges(partialRead.pages)}. بقية الصفحات نستخرجها من طبقة النص المخزّنة في الملف دون أن تُحسب من رصيدك، وقد تكون أرقامها وتواريخها غير دقيقة.`
                : "نفد رصيد استخراج الملفات (OCR)، فسنستخرج النص المخزّن في الملف نفسه دون أن يُحسب من رصيدك. قد تكون الأرقام والتواريخ فيه غير دقيقة، وإن كان الملف صوراً ممسوحة فلن نستخرج منه شيئاً."
            }
          >
            {overCap
              ? `${partialRead.maxFilePages} من ${partialRead.totalPages} صفحة فقط (حدّ الخطة المجانية)`
              : partialRead.pages.length > 0
                ? `${partialRead.pages.length} من ${partialRead.totalPages} صفحة بـOCR، والبقية من نص الملف`
                : "نفد رصيد OCR: سنستخرج نص الملف"}
          </p>
        )}
      </div>
    </div>
  );
}
