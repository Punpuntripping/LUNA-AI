// Every Arabic string of the «قوالبي» screens — COPIED from the web, never
// retyped (mobile/CLAUDE.md). Sources: frontend/components/templates/
// MyTemplatesGrid.tsx, CreateTemplateDialog.tsx, TemplateEditor.tsx,
// TemplateScopeBadge.tsx, frontend/components/workspace/MarkdownDocEditor.tsx,
// frontend/app/templates/[id]/page.tsx, frontend/lib/search/copy.ts
// (SEARCH_PRIVATE_COPY.templates) and frontend/components/sidebar/Sidebar.tsx.
// Change the web first, then copy here.

export const TEMPLATES_COPY = {
  // Sidebar (with «الملفات» on, the collections drop the «ـي»)
  sidebar: "قوالبي",
  sidebarFilesOn: "القوالب",

  // MyTemplatesGrid
  pageTitle: "قوالبي",
  pageSubtitle: "الصيغ التي حفظتها لإعادة استخدامها في عملك القانوني.",
  newTemplate: "قالب جديد",
  searchPlaceholder: "ابحث في قوالبي…",
  searchA11y: "ابحث في قوالبك المحفوظة",
  loadError: "تعذّر تحميل قوالبك. حاول مرة أخرى.",
  emptyTitle: "لا توجد قوالب بعد",
  emptyHint: "أنشئ قالبًا جديدًا، أو احفظ صيغة من إجاباتك لتظهر هنا وتستخدمها في أي محادثة.",
  cardKind: "قالب",
  fromRayhan: "من ريحان",
  untitled: "قالب بدون عنوان",
  deleteTitle: "حذف القالب؟",
  deleteBody: "سيُحذف القالب نهائياً ولا يمكن التراجع عن هذا الإجراء.",
  deleteConfirm: "حذف",
  removeSystemTitle: "إزالة القالب العام من قوالبك؟",
  removeSystemBody: "لن يستخدمه ريحان في كتاباتك بعد الآن.",
  removeSystemConfirm: "إزالة",
  cancel: "إلغاء",

  // TemplateScopeBadge
  scopeSystem: "قالب عام",
  scopeUser: "قالب خاص",

  // CreateTemplateDialog
  createTitle: "إنشاء قالب جديد",
  createDescription: "أدخل عنوان القالب لإنشائه",
  createLabel: "عنوان القالب",
  createPlaceholder: "مثال: قالب عقد إيجار",
  createConfirm: "إنشاء القالب",
  createTitleRequired: "عنوان القالب مطلوب",
  createError: "حدث خطأ أثناء إنشاء القالب",

  // /templates/[id] + TemplateEditor + MarkdownDocEditor
  loadOneError: "حدث خطأ في تحميل القالب",
  titlePlaceholder: "عنوان القالب...",
  bodyPlaceholder: "اكتب محتوى القالب هنا...",
  titleRequired: "العنوان مطلوب",
  systemReadOnly: "قالب عام من ريحان — للقراءة فقط.",
  sources: "المصادر:",
  copyToMine: "انسخ إلى قوالبي",
  copyError: "تعذّر نسخ القالب. حاول مرة أخرى.",
  saving: "جارٍ الحفظ",
  saved: "تم الحفظ تلقائياً",
  autosaves: "التغييرات تُحفظ تلقائياً",
  lastUpdated: "آخر تحديث:",
} as const;
