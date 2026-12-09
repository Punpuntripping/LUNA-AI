/**
 * Limits of a chat attachment — one definition for every place a file enters a
 * conversation: the composer (`ChatInput`) and the «أسئلة المتابعة» sheet's
 * document questions (`FollowUpQuestionsSheet`). Both upload through the same
 * resumable path (`runResumableUpload`, hooks/use-resumable-upload).
 */

/** Most files one message carries. */
export const MAX_ATTACHMENT_FILES = 15;

/**
 * Chat attachments up to 250 MB (ocr_page_budget.md §10): OCR cuts out only
 * the pages it reads, so Mistral's 50 MB limit no longer applies to the file.
 * Matches upload_session_service.ATTACHMENT_MAX_FILE_SIZE and the `documents`
 * bucket limit (migration 217).
 */
export const MAX_ATTACHMENT_FILE_SIZE = 250 * 1024 * 1024;

export const ACCEPTED_ATTACHMENT_TYPES: readonly string[] = [
  "application/pdf",
  "image/png",
  "image/jpeg",
];

/** The `accept` of the hidden file input. */
export const ATTACHMENT_INPUT_ACCEPT = ".pdf,.png,.jpg,.jpeg";

export const ATTACHMENT_TYPE_ERROR_AR = "الملفات المقبولة: PDF، PNG، JPG فقط";
export const ATTACHMENT_SIZE_ERROR_AR = "الحد الأقصى لحجم الملف 250 ميجابايت";

/**
 * Type + size check of a picked batch. Returns the Arabic refusal for the
 * first file that fails, or null when every file may be uploaded.
 */
export function attachmentBatchError(files: readonly File[]): string | null {
  for (const file of files) {
    if (!ACCEPTED_ATTACHMENT_TYPES.includes(file.type)) return ATTACHMENT_TYPE_ERROR_AR;
    if (file.size > MAX_ATTACHMENT_FILE_SIZE) return ATTACHMENT_SIZE_ERROR_AR;
  }
  return null;
}
