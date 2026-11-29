// Attachment limits + checks — the web's ChatInput.tsx (MAX_FILES,
// MAX_FILE_SIZE, ACCEPTED_TYPES and the selection check) and the backend's
// upload_session_service.py (ALLOWED_MIME_TYPES, ATTACHMENT_MAX_FILE_SIZE,
// MAGIC_BYTES). Pure: no React Native, so `npm test` covers it.

export const MAX_ATTACHMENTS = 15;
/** Chat attachments up to 250 MB (web d8072dc, ocr_page_budget.md §10): OCR
 *  cuts out only the pages it reads. Matches the backend's
 *  ATTACHMENT_MAX_FILE_SIZE and the `documents` bucket limit (migration 217). */
export const MAX_ATTACHMENT_BYTES = 250 * 1024 * 1024;

/** What the backend stores (finalize magic-byte checks exactly these three). */
export type UploadMime = "application/pdf" | "image/png" | "image/jpeg";
export const UPLOAD_MIMES: readonly UploadMime[] = ["application/pdf", "image/png", "image/jpeg"];

// Web texts, verbatim (ChatInput.tsx validation messages).
export const MSG_TOO_MANY = `الحد الأقصى ${MAX_ATTACHMENTS} ملفًا`;
export const MSG_BAD_TYPE = "الملفات المقبولة: PDF، PNG، JPG فقط";
export const MSG_TOO_BIG = "الحد الأقصى لحجم الملف 250 ميجابايت";
// use-resumable-upload.ts:82 / :139 / :183.
export const MSG_UPLOAD_FAILED = "فشل رفع الملف. يرجى المحاولة مرة أخرى.";
export const MSG_SESSION_ENDED = "انتهت الجلسة. يرجى تسجيل الدخول مرة أخرى.";
export const MSG_BAD_RESPONSE = "استجابة غير صالحة من الخادم";
// Phone-only.
export const MSG_READ_FAILED = "تعذّرت قراءة الملف من الجهاز";
export const MSG_CONVERT_FAILED = "تعذّر تحويل الصورة — اختر صورة أخرى";
export const MSG_CAMERA_DENIED = "اسمح لريحان باستخدام الكاميرا من إعدادات الجهاز ثم أعد المحاولة";

/** A file the user picked, before any conversion. */
export interface PickedFile {
  uri: string;
  name: string;
  /** Picker-reported size; unknown (null) is measured after preparation. */
  size: number | null;
  /** Picker-reported MIME; may be missing or wrong — the bytes decide later. */
  mimeType: string | null;
}

export type PickedKind = "pdf" | "upload-image" | "convert-image" | "unsupported";

const IMAGE_EXT = /\.(heic|heif|webp|gif|bmp|tiff?|avif)$/i;

/** What a pick will become: kept as-is (PDF / PNG / JPEG), converted to JPEG
 *  (HEIC, WebP… — the backend accepts only the three), or refused. */
export function classifyPick(file: Pick<PickedFile, "name" | "mimeType">): PickedKind {
  const mime = (file.mimeType ?? "").toLowerCase();
  const name = file.name.toLowerCase();
  if (mime === "application/pdf" || (!mime && name.endsWith(".pdf"))) return "pdf";
  if (mime === "image/png" || mime === "image/jpeg" || mime === "image/jpg") return "upload-image";
  if (!mime && /\.(png|jpe?g)$/.test(name)) return "upload-image";
  if (mime.startsWith("image/") || (!mime && IMAGE_EXT.test(name))) return "convert-image";
  return "unsupported";
}

/** The web's up-front check of a whole selection (count, then each file's type
 *  and size). Any failure refuses the whole selection, like the web. */
export function validatePicks(currentCount: number, picks: readonly PickedFile[]): string | null {
  if (currentCount + picks.length > MAX_ATTACHMENTS) return MSG_TOO_MANY;
  for (const p of picks) {
    if (classifyPick(p) === "unsupported") return MSG_BAD_TYPE;
    if (p.size !== null && p.size > MAX_ATTACHMENT_BYTES) return MSG_TOO_BIG;
  }
  return null;
}

/** The real type from the first bytes (backend MAGIC_BYTES), or null. */
export function sniffMime(head: Uint8Array): UploadMime | null {
  if (head.length >= 4 && head[0] === 0x25 && head[1] === 0x50 && head[2] === 0x44 && head[3] === 0x46) {
    return "application/pdf"; // %PDF
  }
  if (head.length >= 4 && head[0] === 0x89 && head[1] === 0x50 && head[2] === 0x4e && head[3] === 0x47) {
    return "image/png"; // \x89PNG
  }
  if (head.length >= 3 && head[0] === 0xff && head[1] === 0xd8 && head[2] === 0xff) return "image/jpeg";
  return null;
}

/** Message-bubble chip type (contracts `Attachment.attachment_type`). */
export function attachmentTypeFor(mime: string): "pdf" | "image" | "file" {
  if (mime === "application/pdf") return "pdf";
  return mime.startsWith("image/") ? "image" : "file";
}

/** Web AttachmentUploadCard formatBytes — Latin digits (toFixed never localises). */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** `IMG_1234.HEIC` → `IMG_1234.jpg` once converted. */
export function withJpegExtension(name: string): string {
  const base = name.replace(/\.[^./\\]+$/, "");
  return `${base || "صورة"}.jpg`;
}

// --- readable names for photos (QA F9) -----------------------------------------
// The image picker names its cache copies with a UUID (`2d0394d3-….jpeg` —
// every Android camera shot); that is what the chip, the workspace card and the
// agents would show. Camera shots, and photos whose only name is such a UUID,
// get «صورة 2026-10-25 14-03.jpeg» instead. Real names are kept.

const GENERATED_NAME = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(\.[a-z0-9]+)?$/i;

/** A picker-generated UUID name (or none at all) — not a name the user knows. */
export function isGeneratedFileName(name: string | null | undefined): boolean {
  const trimmed = (name ?? "").trim();
  return trimmed.length === 0 || GENERATED_NAME.test(trimmed);
}

const IMAGE_EXT_BY_MIME: Record<string, string> = {
  "image/jpeg": ".jpeg",
  "image/jpg": ".jpeg",
  "image/png": ".png",
  "image/heic": ".heic",
  "image/heif": ".heif",
  "image/webp": ".webp",
};

/** The image's extension, from its file name / URI, else its MIME, else `.jpeg`.
 *  (The uploader still swaps it for `.jpg` when it converts the bytes.) */
export function imageExtension(nameOrUri: string | null | undefined, mimeType: string | null | undefined): string {
  const m = /\.([a-z0-9]{2,5})$/i.exec((nameOrUri ?? "").split(/[?#]/)[0]);
  if (m) return `.${m[1].toLowerCase()}`;
  return IMAGE_EXT_BY_MIME[(mimeType ?? "").toLowerCase()] ?? ".jpeg";
}

const pad2 = (n: number) => String(n).padStart(2, "0");

/** «صورة 2026-10-25 14-03.jpeg» — local time, Latin digits, no `:` (illegal
 *  in file names on Windows). `index` ≥ 1 numbers photos of one selection. */
export function photoFileName(at: Date, extension: string, index = 0): string {
  const date = `${at.getFullYear()}-${pad2(at.getMonth() + 1)}-${pad2(at.getDate())}`;
  const time = `${pad2(at.getHours())}-${pad2(at.getMinutes())}`;
  const suffix = index >= 1 ? ` (${index})` : "";
  return `صورة ${date} ${time}${suffix}${extension}`;
}
