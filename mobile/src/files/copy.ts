// Every Arabic string of the «الملفات» / «الخيوط» screens that is not a wire
// label (type names, card states, owner classes, the approval question, angle
// kinds… live in `@contracts` — files.ts / angles.ts / file-refs.ts).
//
// COPIED from the web, never retyped (mobile/CLAUDE.md): `FILES_COPY` =
// frontend/components/files/copy.ts, `ANGLES_COPY` =
// frontend/components/files/angles/copy.ts, `FILES_INLINE_COPY` = the few
// strings the web writes inline in its components (source named per line).
// Change the web first, then copy here.

export const FILES_COPY = {
  // Sidebar / page
  sidebarConversations: "المحادثات",
  sidebarFiles: "الملفات",
  pageTitle: "الملفات",
  /** Subtitle before the first file arrives (with files it is the count). */
  pageSubtitleEmpty: "الملفات التي ترسلها في محادثاتك تُجمع هنا.",
  /** «120 ملفًا من محادثاتك» — the count comes from `formatFileCount`. */
  pageSubtitleSuffix: "من محادثاتك",

  // Pane
  paneTitle: "المخرجات",
  paneItemsTab: "العناصر",
  paneFilesTab: "الملفات",
  paneFilesEmpty: "لا توجد ملفات بعد",
  addItem: "إضافة عنصر",
  addFile: "إضافة ملف",
  fromLibrary: "من الملفات",

  // Library list
  allChip: "الكل",
  typeChipsLabel: "تصفية حسب نوع المستند",
  loadError: "تعذّر تحميل ملفاتك",
  retry: "إعادة المحاولة",
  emptyTitle: "لا توجد ملفات بعد",
  emptyHint:
    "الملفات التي ترسلها في المحادثات تُجمع هنا تلقائيًا بعد استخراج نصها، مرتبةً حسب نوع المستند.",
  upload: "رفع ملف",
  soon: "قريبًا",

  // Card
  cardMenu: "خيارات الملف",
  open: "فتح",
  addToConversation: "أضف إلى محادثة",
  removeFromLibrary: "حذف من الملفات",
  noSummary: "لا يوجد ملخص بعد",
  /** Owner, 2026-11-20: advise re-attaching, with no reason given. */
  reattachAdvised: "ننصح بإعادة إرفاق هذا الملف",
  /** The quiet marker on a file that opens as an outline (`has_sections`). */
  hasSections: "مقسّم إلى أقسام",

  // Delete confirmation (§3.7)
  deleteTitle: "حذف من الملفات",
  deleteBody:
    "سيُحذف هذا الملف من «الملفات» ولن يظهر عند إرفاق الملفات بعد الآن، ويبقى كما هو داخل المحادثات التي استُخدم فيها.",
  deleteConfirm: "حذف من الملفات",
  cancel: "إلغاء",
  deleteError: "تعذّر حذف الملف، حاول مرة أخرى",

  // Viewer (§3.3)
  original: "الملف الأصلي",
  extractedText: "النص المستخرج",
  copyText: "نسخ النص",
  purged: "حُذف الملف الأصلي بعد انتهاء مدة الاحتفاظ",
  summary: "الملخص",
  sections: "الأقسام",
  expandAll: "توسيع الكل",
  collapseAll: "طيّ الكل",
  metadataTag: "بيانات المستند",
  /** seg-v5.2 section owner: the filter above the sections and «قدّمه: …» on a row. */
  ownerFilterLabel: "تصفية حسب صاحب القسم",
  broughtBy: "قدّمه",
  emptySection: "لا يحتوي هذا القسم على نص",
  /**
   * The disclosure of the official articles a section cites — under a section,
   * a full-text file and the «الخيوط» section popup. Owner 2026-11-27: named
   * «الإحالات», like the references' disclosure (the pane card keeps its stored
   * name «النصوص المثبّتة»).
   */
  pinnedTexts: "الإحالات",
  noText: "لا يوجد نص مستخرج لهذا الملف",
  backToLibrary: "الملفات",
  fileNotFound: "لم نجد هذا الملف في ملفاتك",
  fileLoadError: "تعذّر تحميل الملف",
} as const;

export const ANGLES_COPY = {
  /** The switch at the front of «الملفات» (owner 2026-11-24): «الخيوط» first, «الملفات» open by default.
   *  The user-facing name of an angle is «خيط» (owner 2026-11-24: "change الاوجه للخيوط"). */
  viewAngles: "الخيوط",
  viewFiles: "الملفات",
  viewSwitchLabel: "عرض الخيوط أو الملفات",
  /** Above the angles: what they are, and that they are analysis. */
  intro: "تحليل آلي يقترح الحجج التي تستحق البحث في الملفات التي أرسلتها معًا في رسالة واحدة — راجعه قبل الاعتماد عليه.",
  /** A map's heading: «رسالة أمس · ملفان · 8 خيوط». */
  message: (date: string) => (date ? `رسالة ${date}` : "رسالة"),
  noConversation: "محادثة",
  openMap: "عرض الخيوط",
  openConversation: "افتح المحادثة",
  backToFiles: "الملفات",
  loadError: "تعذّر تحميل الخيوط",
  retry: "إعادة المحاولة",
  mapGone: "هذه الخيوط لم تعد محدّثة — ربما تغيّر أحد ملفاتها.",
  libraryEmptyTitle: "لا توجد خيوط بعد",
  libraryEmptyHint:
    "تُستخرج الخيوط من الملفات التي ترسلها معًا في رسالة واحدة في المحادثة، بعد قراءتها وتقسيمها.",

  // Client
  client: "الموكّل",
  clientUnknown: "جانب الموكّل غير واضح من كلامك — الخيوط مقترحة لكل طرف",
  clientBasis: "كيف عُرف",
  inOtherDocuments: "صفته في المستندات الأخرى",

  // Map
  map: "الخريطة",
  mapHint: "كل سطر خيط يربط أقسامه بين المستندات. اضغط رقم القسم لقراءته، أو الخيط لتفاصيله.",
  mapHintSingle: "كل سطر خيط وأرقام أقسامه. اضغط رقم القسم لقراءته، أو الخيط لتفاصيله.",
  sectionLabel: (seq: number) => `القسم ${seq}`,
  showOnMap: "على الخريطة",
  scrollHint: "اسحب لرؤية بقية المستندات",

  // Cards
  angles: "الخيوط",
  crossDocument: "يربط بين المستندات",
  forParty: "لصالح",
  legalQuestion: "سؤال البحث",
  weakness: "ما يضعفه",
  sections: "الأقسام التي يستند إليها",
  ocrSuspect: "قد يكون خطأ قراءة",
  ocrSuspectHint: "يعتمد على رقم أو تاريخ قد يكون قُرئ خطأً من صورة الملف — تحقّق منه في الأصل",
  strength: "القوة",

  // Gaps
  gaps: "الفجوات",
  gapsHint: "تعارض بين المستندات، أو شيء ناقص، أو نقطة بلا رد",

  // Left out
  leftOut: "ملفات في الرسالة لم تدخل الخريطة",

  // Section dialog
  owner: "صاحبه",
  broughtBy: "قدّمه",
  pages: "الصفحات",
  anglesOfSection: "الخيوط التي تستند إليه",
  emptySection: "لا يحتوي هذا القسم على نص",
  close: "إغلاق",
} as const;

/** Inline strings of the web's files components (not in its copy objects). */
export const FILES_INLINE_COPY = {
  /** FileMatchDialog — the popup's title, several / one picked file(s) found. */
  matchTitleMany: "ملفات موجودة ضمن ملفاتك",
  matchTitleOne: "ملف موجود ضمن ملفاتك",
  /** FileMatchDialog — a file's tab label «الملف 2», plus « (تمت الإجابة)» once answered. */
  matchItem: (n: number) => `الملف ${n}`,
  matchAnswered: " (تمت الإجابة)",
  /** FileDocCard `formatLabel` — an untyped image file (a PDF reads «PDF»). */
  imageFormat: "صورة",
  /** AngleCard — the sections list toggle. */
  showLess: "عرض أقل",
  showAll: (count: number) => `عرض الكل (${count})`,
  /** ChatInput — a library file that could not be attached (non-Arabic error). */
  attachFailed: "تعذّر إرفاق الملف",
  /** ChatInput — a library file's chip name when it has neither filename nor title. */
  fileFallbackName: "ملف",
} as const;
