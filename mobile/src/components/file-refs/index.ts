// «من مستنداتك» — the report's `[F3·S7]` / `[F3]` file refs (gap #25, plan
// .claude/plans/mobile/10_web_parity.md WP-G). Mounting lives in the host
// (ArtifactBody) — see `useReportFileRefs`.
export { FileRefChip, FileRefSquare } from "./FileRefChip";
export { FileRefList, type FileRefListProps } from "./FileRefList";
export { FileRefSectionSheet, type FileRefSectionSheetProps } from "./FileRefSectionSheet";
export { useReportFileRefs, type ReportFileRefs } from "./use-report-file-refs";
