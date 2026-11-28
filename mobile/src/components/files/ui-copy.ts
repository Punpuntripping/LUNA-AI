// Strings the «الملفات» screens render that live outside the web's files copy
// objects (those are `FILES_COPY` / `ANGLES_COPY` in `@/files/copy`). COPIED
// from the web, never retyped (mobile/CLAUDE.md) — source named per line.

export const FILES_UI_COPY = {
  /** frontend/lib/search/copy.ts `SEARCH_PRIVATE_COPY.files`. */
  searchPlaceholder: "ابحث في الملفات…",
  searchA11y: "ابحث في عناوين الملفات وملخصاتها",
  /** frontend/lib/search/copy.ts `SEARCH_COPY.clear` / `emptyTitle` / `emptyHint` (SearchEmptyState). */
  searchClear: "مسح البحث",
  searchEmptyTitle: "لا توجد نتائج",
  searchEmptyHint: "جرّب كلمات بحث أخرى",
} as const;
