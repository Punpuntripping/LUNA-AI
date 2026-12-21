import { Building2, Gavel, HardHat, Home, Landmark, Scale } from "lucide-react";
import {
  ClosingSection,
  ComprehensiveSection,
  SourcesSection,
  laws,
  type HeroCount,
  type SourceCard,
} from "@/components/learn/campaign/CampaignBlocks";
import {
  DoorsHero,
  SituationSubBlock,
  SituationsSection,
  StorySection,
  type Door,
  type Situation,
  type StoryBeat,
  type StoryDocument,
} from "@/components/learn/campaign/SituationBlocks";

/**
 * «ريحان والمقاولات والعقار» — the landing page of the contractors +
 * real-estate X campaign x2619c (/learn/contracting-real-estate).
 *
 * REDESIGN 2026-12-21 (owner): "not based on hooks, but based on situation,
 * solution style", for TWO readers — the contractor or real-estate owner
 * (#contractors) and the person building a home (#building). Each situation is
 * told as a scene, and next to it what Rayhan gives for it. The 2026-12-19
 * version put the ads' hooks on the cards word for word.
 *
 * Sources, in the marketing repo's `marketing_content/X/ads/`:
 *   contractors_pains_ads_ar.md                the 20 ads (G1–G5, M1–M5, S1–S10)
 *   contractors_pains_deepsearch_results_ar.md what Rayhan's answers to them
 *                                              cited, quotes checked (12-19)
 * and the story: conversation 2cba9a33 (the showcase account, 2026-11-06).
 *
 * EVERY AD LANDS ON AN ANCHOR — the ids below are in the live ads' URLs
 * (campaign_x2619c_contracting.md), so never rename one without the campaign:
 *   G1 #building · G2 #buyers · G3 #contractors · G4 #building · G5 #buyers
 *   M1 #late-dues · M2 #contractors · M3 #off-plan · M4 #occupancy · M5 #floors
 *   S1 #subcontractor · S2 #no-contract · S3 #etimad · S4 #insurance
 *   S5 #occupancy · S6 #floors · S7 #fines · S8 #off-plan · S9 #defects · S10 #land
 * The buyers' situations (G2, G5, M3, S8–S10) are now a block inside the
 * home section, «وإن اشتريت بيتك بدل أن تبنيه», so their anchors still land.
 * New, no ad: #landlord, #warranty, #story.
 *
 * CLAIMS. Each «ما يعطيك ريحان» line claims only what that situation's checked
 * answer cited (the results file); the two new situations rest on the story's
 * conversation. Quotes in «» are verbatim from the row named, checked
 * 2026-12-21:
 *   - نظام المعاملات المدنية م171, م469/1, م167/ب, م338/1, م339/أ (chunks_v2
 *     17642_reg_070). The stored chunk TITLES are wrong — the conversation's
 *     answer cited «المادة 266» and «المادة 102» for texts that are م466/1 and
 *     م167/ب — so article numbers come from the headings inside the text.
 *   - اللائحة التنفيذية لنظام تطبيق كود البناء السعودي: م18 (decide on an
 *     occupancy certificate in 3 working days) and the article added as م29
 *     by ministerial decision 56 of 3/3/1441 (ten-year warranty; any clause
 *     exempting the contractor is void).
 *   - نظام بيع وتأجير مشروعات عقارية على الخارطة م20/1.
 *   - بلدي «طلب تأمين ضد العيوب الخفية» (services).
 *   - ديوان المظالم 3969 (1440هـ): «الكتابة والتوثيق قدر زائد…» — a festival
 *     fireworks contract, so it is shown as a principle, not a contractor case.
 *   - ديوان المظالم 3190 (الطائف، 1444هـ): a seller fined after the sale. The
 *     judgment's own words, NOT the summary's «العبرة في نسبة مخالفات البناء».
 *   - المحكمة التجارية 11619 (1442هـ, upheld on appeal): the contractor
 *     blamed the residents' changes; the court went with the expert.
 *   - المحكمة التجارية 9190 (1442هـ): «إعادة دهان الأبواب بالكامل».
 *   Judgment pages linked here returned 200 on 2026-12-21.
 * Still kept off the page, as before: S3's 70% threshold; S6's ruling quote
 * (impossible date on the row); any law for S4 (only the بلدي service was
 * verified); نظام البلديات والقرى (no answer cited it); judgments for S8/S9.
 *
 * COUNTS — the numbers the PUBLIC pages showed on 2026-12-19, rounded DOWN:
 *   regulations: /library/real-estate 173 + /library/municipalities-urban-
 *     planning 386 + /library/housing 154 = 713 shown; the three sectors hold
 *     580 distinct documents (they overlap) → «+550»
 *   /judgments/courts/المحكمة-التجارية 19,243 → «+19,000»
 *   /library/real-estate/judgments 1,126 → «+1,100»
 *   /judgments/courts/ديوان-المظالم-إدارية 2,164 → «+2,100»
 *   /library/municipalities-urban-planning/compliance 141 → «+140»
 * Re-read the pages before changing a digit; never round up.
 *
 * Never: «يغنيك عن المحامي», «استشارة قانونية», guarantees, prices, the
 * trial's length. «البحث الشامل» and الكاتب are paid plans only: never put
 * «مجاناً» next to them.
 */

const COMMERCIAL_COURT_HREF = "/judgments/courts/المحكمة-التجارية";
const GRIEVANCES_ADMIN_HREF = "/judgments/courts/ديوان-المظالم-إدارية";

const CIVIL_LAW_HREF = "/regulations/نظام-المعاملات-المدنية";
const BUILDING_CODE_REG_HREF = "/regulations/اللائحة-التنفيذية-لنظام-تطبيق-كود-البناء-السعودي";
const OFF_PLAN_LAW_HREF = "/regulations/نظام-بيع-وتأجير-مشروعات-عقارية-على-الخارطة";

/** Commercial court, Riyadh, 1442هـ — construction defects in a housing
 *  project; the expert blamed the contractor; upheld on appeal. */
const RULING_HOUSING_DEFECTS_HREF =
  "/judgments/نزاع-تجاري-حول-عيوب-إنشائية-في-مشروع-إسكان-تنموي-ap-11619";
/** Commercial court, Riyadh, 1442هـ — the doors repainted in full. */
const RULING_DOORS_HREF =
  "/judgments/نزاع-تعاقدي-حول-عقد-مقاولة-لتصنيع-وتركيب-أبواب-خشبية-fi-9190";
/** ديوان المظالم, الطائف, 1444هـ — a municipal fine after the sale. */
const RULING_FINE_AFTER_SALE_HREF =
  "/judgments/دعوى-إدارية-يطلب-فيها-المدعي-إلغاء-قرار-أمانة-محافظة-589d020b";

const HERO_COUNTS: readonly HeroCount[] = [
  { value: "+550", label: "نظام ولائحة ذات علاقة" },
  { value: "+19,000", label: "حكم من المحكمة التجارية" },
  { value: "+1,100", label: "حكم في قضايا عقارية" },
];

const DOORS: readonly Door[] = [
  {
    href: "#contractors",
    icon: HardHat,
    title: "أنا مقاول أو عقاري",
    sub: "خلافك مع مالك المشروع أو المقاول الرئيسي أو جهة حكومية، أو ضرر وقع من مبنى تملكه.",
    pains: ["مستحقات متأخرة", "مقاول باطن", "عمل بلا عقد مكتوب", "تقييم اعتماد", "مبنى مؤجّر"],
  },
  {
    href: "#building",
    icon: Home,
    title: "أبني بيتي",
    sub: "مع المقاول ومع البلدية، من رخصة البناء إلى ما بعد السكن، أو اشتريت بيتك جاهزاً.",
    pains: ["رخصة البناء", "تأمين العيوب الخفية", "شهادة الإشغال", "عيوب بعد السكن", "مخالفة بلدية"],
  },
];

const SOURCES: readonly SourceCard[] = [
  {
    icon: Scale,
    tint: "text-sky-600 dark:text-sky-400",
    name: "الأنظمة ذات العلاقة",
    count: "+550",
    unit: "نظام ولائحة ودليل في العقار والبلديات والإسكان",
    body: "مفهرسة مادةً مادة، ومعها نظام المعاملات المدنية ونظام الإثبات.",
    links: [
      { label: "العقار", href: "/library/real-estate/regulations" },
      { label: "البلديات", href: "/library/municipalities-urban-planning/regulations" },
      { label: "الإسكان", href: "/library/housing/regulations" },
    ],
  },
  {
    icon: Gavel,
    tint: "text-amber-600 dark:text-amber-400",
    name: "أحكام المحكمة التجارية",
    count: "+19,000",
    unit: "حكم",
    body: "ومنها آلاف الأحكام في نزاعات المقاولين، بوقائعها وأسبابها ومنطوقها.",
    links: [{ label: "تصفّحها في المكتبة", href: COMMERCIAL_COURT_HREF }],
  },
  {
    icon: Home,
    tint: "text-amber-600 dark:text-amber-400",
    name: "أحكام القضايا العقارية",
    count: "+1,100",
    unit: "حكم في قطاع العقار",
    body: "في نزاعات الملكية والبيع والإيجار والقسمة.",
    links: [{ label: "تصفّحها في المكتبة", href: "/library/real-estate/judgments" }],
  },
  {
    icon: Landmark,
    tint: "text-rose-600 dark:text-rose-400",
    name: "ديوان المظالم",
    count: "+2,100",
    unit: "حكم من الدوائر الإدارية",
    body: "ومنها أحكام في رفض رخص البناء وفي المخالفات البلدية.",
    links: [{ label: "تصفّحها في المكتبة", href: GRIEVANCES_ADMIN_HREF }],
  },
  {
    icon: Building2,
    tint: "text-emerald-600 dark:text-emerald-400",
    name: "دليل الخدمات الحكومية",
    count: "+140",
    unit: "دليل خدمة في البلديات والتخطيط العمراني",
    body: "خطوات الخدمة وشروطها ومستنداتها، لتعرف كيف تنفّذ ما يقرره النظام.",
    links: [
      { label: "تصفّحها في المكتبة", href: "/library/municipalities-urban-planning/compliance" },
    ],
  },
];

/** In force — checked in contractors_pains_ads_ar.md («Numbers and names»). */
const KEY_LAWS = [
  "نظام المعاملات المدنية",
  "نظام الإثبات",
  "نظام تطبيق كود البناء السعودي",
  "اشتراطات إنشاء المباني السكنية",
  "نظام إجراءات التراخيص البلدية",
  "لائحة الجزاءات عن المخالفات البلدية",
  "نظام بيع وتأجير مشروعات عقارية على الخارطة",
  "نظام التسجيل العيني للعقار",
  "نظام المنافسات والمشتريات الحكومية",
  "نظام تصنيف المقاولين",
] as const;

const COMMERCIAL_JUDGMENTS = { kind: "judgments", name: "أحكام المحكمة التجارية" } as const;
const BUILDING_CODE_REG = "اللائحة التنفيذية لنظام تطبيق كود البناء السعودي";

// ---------------------------------------------------------------------------
// The contractor or real-estate owner — G3 and M2 land on the section.
// ---------------------------------------------------------------------------

const CONTRACTOR_SITUATIONS: readonly Situation[] = [
  {
    id: "late-dues",
    tag: "مقاول",
    situation:
      "سلّمت أعمالك لمالك المشروع، ومضت الأشهر ومستحقاتك لم تُصرف، وكلما سألت جاءك موعد جديد.",
    gives: [
      "ما يثبت حقك في المستحقات",
      "أين تطالب بها",
      "تعويضك عن التأخر في الوفاء",
      "كيف حكمت المحاكم التجارية في مطالبات مثلها",
    ],
    quote: {
      kind: "law",
      text: "إذا تأخر المدين في تنفيذ التزامه وجب عليه تعويض الدائن عما يلحقه من ضرر بسبب التأخير، ما لم يثبت أن تأخير الوفاء بسبب لا يد له فيه.",
      source: "نظام المعاملات المدنية · المادة 171",
      href: CIVIL_LAW_HREF,
    },
    chips: [...laws("نظام المعاملات المدنية"), COMMERCIAL_JUDGMENTS],
  },
  {
    id: "subcontractor",
    tag: "مقاول باطن",
    situation:
      "نفّذت أعمالك من الباطن، والمقاول الرئيسي استلم مستحقاته من المالك، وأنت لم يصلك ريال.",
    gives: [
      "ما يثبت حقك في أجرك",
      "أين تطالب",
      "كيف حكمت المحاكم التجارية في نزاعات بين مقاول الباطن والمقاول الرئيسي",
    ],
    quote: {
      kind: "law",
      text: "يلتزم صاحب العمل بالوفاء بالأجر عند تسلم العمل المتفق عليه، ما لم يتفق على خلاف ذلك.",
      source: "نظام المعاملات المدنية · المادة 469",
      href: CIVIL_LAW_HREF,
    },
    chips: [...laws("نظام المعاملات المدنية"), COMMERCIAL_JUDGMENTS],
  },
  {
    id: "no-contract",
    tag: "مقاول",
    situation:
      "اتفقت مع المالك شفهياً وبدأت العمل، والآن يقول لك: ما اتفقنا على هذا.",
    gives: [
      "هل يشترط النظام الكتابة لصحة العقد",
      "كيف تثبت اتفاقك دون عقد مكتوب، وبأي وسائل الإثبات",
    ],
    quote: {
      kind: "judgment",
      text: "الكتابة والتوثيق قدر زائد لا يشترط لصحة العقد",
      source: "ديوان المظالم · الدائرة الإدارية · 1440هـ",
    },
    chips: laws("نظام الإثبات", "نظام المعاملات المدنية"),
  },
  {
    id: "etimad",
    tag: "متعاقد مع جهة حكومية",
    situation:
      "نزل تقييم أدائك في منصة اعتماد، وتخشى أن يُمنع التعامل معك في العقود الحكومية.",
    gives: [
      "ما يترتب على تقييم الأداء في العقود الحكومية",
      "متى يُحال المتعاقد إلى اللجنة المختصة بالنظر في منع التعامل معه",
      "ما تستطيع فعله",
    ],
    chips: laws(
      "نظام المنافسات والمشتريات الحكومية",
      "اللائحة التنفيذية لنظام المنافسات والمشتريات الحكومية",
    ),
  },
  {
    id: "landlord",
    tag: "مالك عقار",
    situation:
      "سقط بلاط واجهة عمارتك على سيارة أحد المستأجرين، وهي المرة الثانية.",
    gives: [
      "متى يضمن المقاول عيوب البناء، ومتى تبقى المسؤولية عليك",
      "ما يجب أن تثبته لتقوم مسؤوليته",
      "كيف حكمت المحاكم التجارية في عيوب البناء",
      "إلزامه بإعادة التشطيب على نفقته، إلى جانب التعويض",
    ],
    chips: [...laws(BUILDING_CODE_REG, "نظام المعاملات المدنية"), COMMERCIAL_JUDGMENTS],
    link: { label: "تابع هذه المحادثة خطوة خطوة", href: "#story" },
  },
];

// ---------------------------------------------------------------------------
// One conversation, start to finish — 2cba9a33, 2026-11-06. The reader's
// messages are as written; Rayhan's replies are in brief.
// ---------------------------------------------------------------------------

const STORY: readonly StoryBeat[] = [
  {
    you: ["فيه بلاط سقط على سيارة واحد من المستاجرين هل اقدر اقاضي المقاول؟"],
    label: "يجيبك، ثم يسألك عمّا يحسم حالتك",
    answer:
      "نعم، بشرط: يضمن المنفذ العيوب الخفية التي تهدد متانة البناء عشر سنوات من تاريخ شهادة الإشغال، إذا كان السقوط من عيب في التنفيذ. أما إن كان سببه قِدم المبنى أو إهمال الصيانة، فالمسؤولية عليك بصفتك حارساً للبناء.",
    asks: "هل تعرف عمر المبنى وتاريخ شهادة الإشغال؟",
  },
  {
    you: ["المبنى ما زال ضمن مدة الضمان العشرية، وشهادة الإشغال صادرة قبل أقل من عشر سنوات"],
    label: "يحدد ما يجب أن تثبته",
    answer:
      "أربعة عناصر مجتمعة: أن المقاول هو منفذ البناء، وأن الواقعة خلال العشر سنوات، وأن السقوط من عيب خفي في التنفيذ يهدد متانة البناء، وأن تلف السيارة نتيجة مباشرة له. والفيصل تقرير خبير تندبه المحكمة.",
    quote: {
      kind: "law",
      text: "يكون المصمم المشرف على تنفيذ البناء والمنفذ مسؤولين بالتضامن عن تعويض المالك عما يحدث خلال عشر سنوات-من تاريخ صدور شهادة الإشغال-من تهدم كلي أو جزئي فيما شيداه من مبان أو أقاماه من منشآت وعن كل عيب خفي يهدد متانة البناء وسلامته.",
      source: `${BUILDING_CODE_REG} · المادة 29`,
      href: BUILDING_CODE_REG_HREF,
    },
  },
  {
    you: ["دور على سوابق"],
    label: "يأتيك بالأحكام في وقائع مثلها",
    answer:
      "في نزاع على عيوب إنشائية في مشروع إسكان، دفع المقاول بأن العيوب من تعديلات أجراها السكان، فأخذت المحكمة التجارية بتقرير الخبير الذي نسبها إلى تقصيره، وأيّدت محكمة الاستئناف الحكم. فالمفتاح تقرير الخبير، لا مجرد وجود الضمان.",
    quote: {
      kind: "judgment",
      text: "…وبما أنه من الثابت للدائرة حسب تقرير الخبير أن العيوب الإنشائية في المشروع بسبب تقصير المدعى عليها بالوفاء بالعقد فأنها تتحمل كافة الآثار المترتبة على ذلك…",
      source: "المحكمة التجارية بالرياض · 1442هـ",
      href: RULING_HOUSING_DEFECTS_HREF,
    },
  },
  {
    you: [
      "هذي المشكلة حصلت للمرة الثانية، هل من الممكن ان الزم المقاول يعيد تشطيب البلاط الخارجي كاملا",
    ],
    label: "يبحث لك عن إصلاح، لا عن تعويض فقط",
    answer:
      "نعم: تطلب إلزامه بإعادة التشطيب كاملاً إلى جانب التعويض، فإن امتنع جاز لك بإذن المحكمة أن تنفّذه على نفقته. وتكرار السقوط قرينة قوية على أنه عيب في التنفيذ، لا حادث عابر.",
    quote: {
      kind: "law",
      text: "إذا لم يقم المدين بتنفيذ التزامه، جاز للدائن أن يطلب إذناً من المحكمة في تنفيذ الالتزام على نفقة المدين إذا كان هذا التنفيذ ممكناً…",
      source: "نظام المعاملات المدنية · المادة 167",
      href: CIVIL_LAW_HREF,
    },
    link: {
      label: "ومن الأحكام: إلزام مقاول بإعادة دهان الأبواب بالكامل",
      href: RULING_DOORS_HREF,
    },
  },
  {
    you: ["ادمجها كلها بتحليل قانوني واحد"],
    label: "يجمع ما سبق في تحليل واحد",
    answer:
      "أساس مسؤولية المقاول، وما يجب أن تثبته، وطلب إعادة التشطيب كاملاً، والرجوع عليه بما تدفعه للمستأجر، وأخطر دفاع ستواجهه: أن السقوط من إهمال الصيانة أو سوء الاستعمال.",
  },
];

const STORY_DOCUMENT: StoryDocument = {
  you: "اكتبها بوكيل الكتابة",
  title: "تحليل قانوني لمسؤولية المقاول عن سقوط البلاط الخارجي وموقع مالك المبنى من النزاع",
  sections: [
    "الوقائع محل التحليل",
    "أساس مسؤولية المقاول",
    "العناصر الواجب إثباتها عنصراً عنصراً",
    "الإثبات العملي",
    "السوابق القضائية وأثرها على الواقعة",
    "موقع المالك من النزاع",
    "الطلبات الممكنة: التنفيذ العيني والتعويض",
    "التوصية والخلاصة",
    "بيانات يلزم استكمالها",
  ],
  note: "يكتبه الكاتب في مساحة العمل بجانب المحادثة، وتحرّره أو تطلب تعديله. الكاتب متاح في الباقات المدفوعة.",
};

// ---------------------------------------------------------------------------
// The person building a home — G1 and G4 land on the section. In the order a
// home is built: permit → contractor → occupancy → living in it → selling it.
// ---------------------------------------------------------------------------

const BUILDING_SITUATIONS: readonly Situation[] = [
  {
    id: "floors",
    tag: "الرخصة",
    situation: "طلبت رخصة لبناء أدوار أكثر فرفضت البلدية، وجارك بنى أدواراً أكثر.",
    gives: [
      "اشتراطات البناء في حالتك: عدد الأدوار والارتدادات ونسب البناء",
      "كيف حكم ديوان المظالم في قرارات رفض رخص البناء",
    ],
    chips: [
      ...laws("اشتراطات إنشاء المباني السكنية"),
      { kind: "judgments", name: "أحكام ديوان المظالم" },
    ],
  },
  {
    id: "insurance",
    tag: "المقاول",
    situation:
      "المقاول يرفض تفعيل وثيقة التأمين ضد العيوب الخفية، ويطلب منك مبلغاً زائداً عليها.",
    gives: [
      "ما يلزم المقاول في وثيقة التأمين ضد العيوب الخفية",
      "من يسدد رسومها",
      "خطوات الخدمة في منصة بلدي",
    ],
    quote: {
      kind: "service",
      text: "بعد سداد رسوم التأمين من المقاول يتم اصدار وثيقة التأمين ضد العيوب الخفية",
      source: "طلب تأمين ضد العيوب الخفية · بلدي",
    },
  },
  {
    id: "occupancy",
    tag: "شهادة الإشغال",
    situation:
      "انتهى بناء بيتك، والكهرباء الدائمة متوقفة على شهادة الإشغال، وطلبك معلّق.",
    gives: [
      "ما تتطلبه شهادة الإشغال وما قد يعطّلها",
      "لماذا يتوقف عليها إيصال التيار الدائم",
      "المدة التي يلزم البت في طلبك خلالها",
    ],
    quote: {
      kind: "law",
      text: "يجب البت في طلب إصدار شهادة الإشغال بعد التحقق من تطبيق متطلبات واشتراطات الكود خلال ثلاثة أيام عمل من تاريخ تقديم الطلب.",
      source: `${BUILDING_CODE_REG} · المادة 18`,
      href: BUILDING_CODE_REG_HREF,
    },
    chips: laws("نظام تطبيق كود البناء السعودي", BUILDING_CODE_REG),
  },
  {
    id: "warranty",
    tag: "بعد السكن",
    situation:
      "سكنت بيتك، وبعد سنوات قليلة ظهر عيب في البناء، والمقاول يقول: سلّمتك وانتهى.",
    gives: [
      "ضمان المنفذ والمصمم المشرف عشر سنوات من تاريخ شهادة الإشغال",
      "ما يجب أن تثبته ليقوم الضمان",
      "أن كل شرط يعفي المقاول من الضمان باطل",
    ],
    quote: {
      kind: "law",
      text: "يقع باطلاً كل شرط يقصد به إعفاء المقاول أو المصمم المشرف من الضمان أو الحد منه.",
      source: `${BUILDING_CODE_REG} · المادة 29`,
      href: BUILDING_CODE_REG_HREF,
    },
    chips: laws(BUILDING_CODE_REG),
    link: { label: "شاهد محادثة في عيب مثله", href: "#story" },
  },
  {
    id: "fines",
    tag: "بعد البيع",
    situation: "بعت بيتك، وبعد سنتين وصلتك مخالفة بلدية عليه.",
    gives: [
      "من تلزمه المخالفة البلدية بعد بيع العقار",
      "أثر بقاء رخصة البناء باسمك",
    ],
    quote: {
      kind: "judgment",
      text: "…إذ العبرة في نسبة المخالفة هنا من عدمها أن تكون شخصيّة في حقّ من صدرت منه عيناً، وأن تكون مرتبطة ببناء لا يزال تحت ملكه وتصرّفه المعتبر نظاماً…",
      source: "ديوان المظالم · الدائرة الإدارية · 1444هـ",
      href: RULING_FINE_AFTER_SALE_HREF,
    },
    chips: [
      ...laws("لائحة الجزاءات عن المخالفات البلدية"),
      { kind: "judgments", name: "أحكام ديوان المظالم" },
    ],
  },
];

// ---------------------------------------------------------------------------
// …or bought it — G2 and G5 land on this block.
// ---------------------------------------------------------------------------

const BUYER_SITUATIONS: readonly Situation[] = [
  {
    id: "off-plan",
    tag: "على الخارطة",
    situation: "اشتريت وحدة على الخارطة، والمطوّر أخّر التسليم ويتحجج.",
    gives: [
      "حقك في التعويض إذا تأخر المطوّر دون سبب خارج عن إرادته",
      "ما يحمي أموالك في حساب الضمان",
    ],
    quote: {
      kind: "law",
      text: "يلتزم المطور بإنشاء المشروع العقاري في الموعد المحدد لإنجازه. وفي حال التأخر عن تسليم الأرض أو الوحدة العقارية دون سبب خارج عن إرادته؛ فيستحق المشتري تعويضاً ماديًا يحدد مسبقاً إن كانت أرضاً مطورة، أو أجرة مثل إن كانت وحدة سكنية.",
      source: "نظام بيع وتأجير مشروعات عقارية على الخارطة · المادة 20",
      href: OFF_PLAN_LAW_HREF,
    },
    chips: laws(
      "نظام بيع وتأجير مشروعات عقارية على الخارطة",
      "اللائحة التنفيذية لنظام بيع وتأجير مشروعات عقارية على الخارطة",
    ),
  },
  {
    id: "defects",
    tag: "بيت جاهز",
    situation: "اشتريت بيتاً، وبعد أن سكنته ظهرت فيه عيوب لم يخبرك بها أحد.",
    gives: [
      "ضمان البائع للعيب الخفي ولو لم يكن عالماً به",
      "متى لا يضمنه",
      "ما لك على البائع",
    ],
    quote: {
      kind: "law",
      text: "ويضمن البائع هذا العيب ولو لم يكن عالماً بوجوده.",
      source: "نظام المعاملات المدنية · المادة 338",
      href: CIVIL_LAW_HREF,
    },
    chips: laws("نظام المعاملات المدنية"),
  },
  {
    id: "land",
    tag: "أرض",
    situation: "اشتريت أرضاً، ثم اكتشفت أنها مخصصة لمرفق حكومي.",
    gives: [
      "موقفك من العقد قبل أن تدفع باقي الثمن",
      "أثر علمك بحال الأرض وقت الشراء",
      "كيف حكمت المحاكم في نزاعات مثلها",
    ],
    quote: {
      kind: "law",
      text: "لا يضمن البائع العيب في الحالات الآتية: أ- إذا كان المشتري يعلم بالعيب وقت البيع، أو كان يستطيع أن يتبيّنه بنفسه لو فحص المبيع بعناية الشخص المعتاد؛ ما لم يضمن البائع له سلامة المبيع من عيب بعينه أو كان البائع تعمد إخفاءه…",
      source: "نظام المعاملات المدنية · المادة 339",
      href: CIVIL_LAW_HREF,
    },
    chips: [
      ...laws("نظام المعاملات المدنية"),
      { kind: "judgments", name: "أحكام في نزاعات مثلها" },
    ],
  },
];

export function ContractingRealEstateView() {
  return (
    <main>
      <DoorsHero
        badge="المقاولات والعقار"
        title="ريحان والمقاولات والعقار"
        opening={
          <>
            احكِ لريحان ما حدث في مشروعك أو بيتك،{" "}
            <span className="text-primary">ويخبرك بما لك وما عليك.</span>
          </>
        }
        sub="يجيبك من الأنظمة وأحكام المحاكم، ويسألك عمّا يحسم حالتك، ويأتيك بالأحكام في وقائع مثلها. وكل نقطة في جوابه بمصدرها."
        doors={DOORS}
        counts={HERO_COUNTS}
      />

      <SituationsSection
        id="contractors"
        eyebrow="أنا مقاول أو عقاري"
        title="للمقاول والعقاري"
        intro="مع مالك المشروع، أو المقاول الرئيسي، أو جهة حكومية تعاقدت معها، أو مستأجر تضرّر من مبناك."
        situations={CONTRACTOR_SITUATIONS}
      />

      <StorySection
        id="story"
        eyebrow="محادثة على ريحان"
        title="من سؤال في سطر، إلى تحليل قانوني مكتوب"
        intro="مالك عمارة سقط بلاط واجهتها على سيارة مستأجر. هكذا سارت محادثته مع ريحان."
        beats={STORY}
        document={STORY_DOCUMENT}
        footnote="رسائل المحادثة كما كُتبت، وردود ريحان مختصرة هنا. والنصوص بين «» منقولة كما هي من مصادرها."
        muted
      />

      <SituationsSection
        id="building"
        eyebrow="أبني بيتي"
        title="لمن يبني بيته"
        intro="مع البلدية ومع المقاول، بترتيب ما يمر به بيتك: من الرخصة إلى ما بعد البيع."
        situations={BUILDING_SITUATIONS}
        journey
      >
        <SituationSubBlock
          id="buyers"
          title="وإن اشتريت بيتك بدل أن تبنيه"
          intro="على الخارطة أو جاهزاً، بيتاً أو أرضاً: ما لك على المطوّر والبائع."
          situations={BUYER_SITUATIONS}
        />
      </SituationsSection>

      <SourcesSection
        id="sources"
        title="يبحث في مصادر المقاولات والعقار"
        cards={SOURCES}
        keyLaws={KEY_LAWS}
      />
      <ComprehensiveSection muted />
      <ClosingSection headline="مقاولاً كنت أو عقارياً أو تبني بيتك: احكِ لريحان ما حدث" />
    </main>
  );
}
