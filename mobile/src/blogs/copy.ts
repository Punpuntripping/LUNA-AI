// Every Arabic string of the «مدوناتي» screens — COPIED from the web, never
// retyped (mobile/CLAUDE.md). Sources: frontend/components/blogs/
// MyBlogsGrid.tsx, ImportBlogDialog.tsx, frontend/app/blogs/[token]/page.tsx,
// frontend/components/blog/PublicAnswerView.tsx + BlogArticleView.tsx (the
// reading surface), frontend/components/workspace/ArtifactPreview.tsx +
// ReferencePanel.tsx, frontend/components/workspace/SaveAsBlogDialog.tsx,
// frontend/lib/search/copy.ts (SEARCH_PRIVATE_COPY.blogs) and
// frontend/components/sidebar/Sidebar.tsx. Change the web first, then copy here.

export const BLOGS_COPY = {
  // Sidebar (with «الملفات» on, the collections drop the «ـي»)
  sidebar: "مدوناتي",
  sidebarFilesOn: "المدونات",

  // MyBlogsGrid
  pageTitle: "مدوناتي",
  pageSubtitle: "المقالات التي حفظتها من إجاباتك أو أضفتها برابط.",
  addByLink: "إضافة برابط",
  searchPlaceholder: "ابحث في مدوناتي…",
  searchA11y: "ابحث في مدوناتك المحفوظة",
  loadError: "تعذّر تحميل مدوناتك. حاول مرة أخرى.",
  emptyTitle: "لا توجد مدونات محفوظة بعد",
  emptyHint: "من أي إجابة، اضغط «حفظ كمدونة» لحفظها هنا — ثم يمكنك مشاركتها برابطها الخاص.",
  kindArticle: "مدونة",
  kindQuestion: "سؤال",
  imported: "مستوردة",
  untitled: "بدون عنوان",

  // ImportBlogDialog
  importTitle: "إضافة مدونة برابط",
  importDescription: "الصق رابط مدونة منشورة — من المدونة العامة أو رابطاً وصلك — لتُحفظ نسخة منها في مدوناتك.",
  importLabel: "رابط المدونة",
  importPlaceholder: "https://rayhanai.com/blog/…",
  importHint: "تُحفظ نسخة ثابتة في مدوناتك ويمكنك مشاركتها لاحقاً برابط جديد خاص بك.",
  importRequired: "الصق رابط المدونة.",
  importError: "تعذّر استيراد المدونة. تأكد من الرابط وحاول مرة أخرى.",
  importConfirm: "إضافة",
  importAlreadySaved: "هذه المدونة موجودة لديك مسبقًا",
  importSaved: "تمت الإضافة إلى مدوناتك",
  viewPost: "عرض المدونة",
  close: "إغلاق",
  cancel: "إلغاء",

  // /blogs/[token]
  copyLink: "نسخ الرابط",
  copied: "تم النسخ",
  openPublic: "فتح الصفحة العامة",
  delete: "حذف",
  deleteError: "تعذّر حذف المدونة. حاول مرة أخرى.",
  notFoundTitle: "لم يتم العثور على هذه المدونة",
  notFoundBody: "قد تكون محذوفة أو أن الرابط غير صحيح.",
  backToMine: "العودة إلى مدوناتي",
  deleteTitle: "حذف المدونة",
  deleteBody: "هل أنت متأكد من حذف هذه المدونة؟ سيتوقف الرابط العام عن العمل ولا يمكن التراجع.",

  // Reading surface (PublicAnswerView / BlogArticleView / ArtifactPreview / ReferencePanel)
  question: "السؤال",
  copyAnswer: "نسخ",
  copyArticle: "نسخ المقال",
  byline: "ريحان",
  references: "المراجع",

  // SaveAsBlogDialog's success state
  viewMine: "عرض مدوناتي",
} as const;

/** Subtype → kicker label of a blog snapshot — the blog pages' own map
 *  (PublicAnswerView / BlogArticleView `SUBTYPE_LABEL`), copied. */
export const BLOG_SUBTYPE_LABEL: Record<string, string> = {
  report: "تقرير",
  contract: "عقد",
  memo: "مذكرة",
  summary: "ملخص",
  memory_file: "ذاكرة",
  legal_opinion: "رأي قانوني",
  legal_synthesis: "تحليل قانوني",
  extended_synthesis: "بحث شامل",
};
