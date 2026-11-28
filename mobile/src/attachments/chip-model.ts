import { MSG_ATTACH_FAILED } from "./library";
import { formatBytes } from "./limits";
import type { PendingAttachment } from "./upload-manager";

// What one composer chip says (web AttachmentUploadCard) — pure, so `npm test`
// covers it. LTR runs («42% · 2.1 MB», «PDF») are isolated so they never
// reorder inside the RTL line.

const LRI = "⁦";
const PDI = "⁩";

type ChipFields = Pick<PendingAttachment, "origin" | "status" | "name" | "size" | "progress" | "error">;

export function isChipInFlight(chip: Pick<PendingAttachment, "status">): boolean {
  return chip.status === "preparing" || chip.status === "uploading" || chip.status === "finalizing" || chip.status === "attaching";
}

/** «PDF» from «عقد.pdf»; «FILE» when the name has no extension. */
export function chipExtension(name: string): string {
  const ext = name.split(".").pop()?.toUpperCase();
  return ext && ext !== name.toUpperCase() ? ext : "FILE";
}

/** The chip's second line. */
export function chipStatusText(chip: ChipFields): string {
  if (chip.status === "failed") return chip.error ?? (chip.origin === "library" ? MSG_ATTACH_FAILED : "فشل الرفع");
  if (chip.status === "attaching") return "جارٍ الإرفاق…";
  if (chip.status === "preparing") return "جارٍ التجهيز…";
  const size = chip.size ? ` · ${formatBytes(chip.size)}` : "";
  if (chip.status === "uploading" || chip.status === "finalizing") {
    return `${LRI}${Math.round(chip.progress * 100)}%${size}${PDI}`;
  }
  // Completed: a «الملفات» file has no bytes here — it says where it came from.
  if (chip.origin === "library") return `${LRI}${chipExtension(chip.name)}${PDI} · من الملفات`;
  return `${LRI}${chipExtension(chip.name)}${size}${PDI}`;
}

/** The ✕'s label: a «الملفات» chip only leaves the message. */
export function chipRemoveLabel(chip: Pick<PendingAttachment, "origin" | "status">): string {
  if (chip.origin === "library") return "إزالة من الرسالة";
  return isChipInFlight(chip) ? "إلغاء الرفع" : "حذف الملف";
}
