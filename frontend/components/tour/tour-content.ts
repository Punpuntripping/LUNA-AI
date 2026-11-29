/**
 * Single source for the coach-mark scripts — copy AND the per-step machine
 * contract (anchor ids, what makes the step advance, what the stall-guard
 * button should do, what the engine does on entry). Components render this
 * file and never inline copy, exactly like
 * `components/onboarding/onboarding-content.ts`.
 *
 * TWO SCRIPTS, one per shared demo conversation, picked by the conversation's
 * `demo_key` (`TOUR_SCRIPTS`; shamil_demo_tour.md):
 *   `workspace` — «جولة المخرجات», `TOUR_STEPS` below, on «محادثة تجريبية».
 *                 Everything from here to the «البحث الشامل» section is that
 *                 script, unchanged by the second one.
 *   `shamil`    — the «البحث الشامل» tour, `SHAMIL_TOUR_STEPS`, on «محادثة
 *                 تجريبية — البحث الشامل». See its own header further down.
 * Neither ever runs on the other's conversation.
 *
 * REGISTER (deliberate): the reader already uses ChatGPT/Claude fluently. The
 * composer, the bubbles, copy and regenerate are NOT explained anywhere here.
 * The only genuinely new machinery is the WI — the workspace item, its
 * references, and the library behind them.
 *
 * SCOPE — FIVE steps, one per idea (owner decision 2026-08-15; cut down from
 * thirteen). What survived is the chain a ChatGPT user has never seen: the
 * answer is a snippet of a bigger مخرج · the مخرج itself · its numbers are real
 * references · the source text behind a number · and — the step that closes the
 * tour — that he can hand ريحان a scanned document and be read accurately.
 * What was cut is either self-evident on screen or folded into one line of a
 * surviving step — the chat thread, the WI badge, the two pane exits, الإحالات,
 * the source-card exits, the four reference domains, مشاركة/حفظ كمدونة, and
 * مساحة العمل (visible throughout; it needs no step of its own). Their anchors
 * are still emitted by the components and still listed below, so restoring any
 * of them is a copy-only change inside this file.
 *
 * DATA COUPLING (plan §10 trap 2): steps 3–4 assume the demo conversation's
 * trimmed reference set, as left by migration 128 — **[6]** is an in-force
 * دليل with a library page and 5 إحالات (the Act 3 anchor). Re-trim the
 * reference set and this copy starts lying.
 *
 * ⚠ THAT NUMBER IS HARDCODED IN FIVE PLACES. Migration 128 renumbered the set
 * (it dropped a draft-status نظام that migration 127 had left at [3]), and
 * every one of these has to move together:
 *   this file  — TOUR_ANCHOR_IDS · the step `key` · `anchors` · `cta` text ·
 *                `fallbackClick` · the `TourStoreBeat` union member
 *   TourOverlay — the `case` label and the `focusedReferenceN === N` compare
 * The SQL side is what actually catches a mismatch: 128's verification block
 * asserts [6] is `regulations` and aborts otherwise. If it moves a third time,
 * collapse it into one exported constant first.
 */

import type { DemoKey } from "@/lib/contracts/conversations";

// ---------------------------------------------------------------------------
// Anchors — the `data-tour="…"` contract with the real components.
//
// The five-step script uses only the ones marked LIVE. The rest are kept both
// because the components still emit them and because they are what a restored
// step would point at; an unused id costs nothing at runtime.
// ---------------------------------------------------------------------------

export const TOUR_ANCHOR_IDS = [
  "chat-thread",
  "artifact-chip", // LIVE — step 1
  "citation-6", // LIVE — step 3
  "wi-body", // LIVE — step 2
  "wi-badge",
  "pane-close",
  "pane-back",
  "ref-card-9",
  "source-dialog", // LIVE — step 4
  "ref-crossrefs",
  "ref-exits",
  "wi-action-bar",
  "workspace-add",
  /**
   * LIVE — step 5. The composer's «+».
   *
   * On the demo conversation this resolves to the DISABLED twin that
   * `ChatInput`'s demo branch renders in place of the real composer (the real
   * `ComposerPlusMenu` trigger is not on this screen at all). Both carry the
   * attribute, so the step also works if the tour is reopened from the sidebar
   * inside an ordinary conversation.
   */
  "composer-add",

  // --- «البحث الشامل» script (SHAMIL_TOUR_STEPS) --------------------------
  /** LIVE — shamil 1. The «الأقسام» block of an opened file (`FileSections`). */
  "shamil-sections",
  /** LIVE — shamil 2. The «الخيوط» stack in the pane's «الملفات» (`PaneFilesTab`). */
  "shamil-threads",
  /**
   * LIVE — shamil 3, and the shamil auto-start's "the chat has painted" probe.
   * The «بحث شامل — الخطة المقترحة» card's frame in chat (`MessageBubble`).
   */
  "shamil-plan-card",
  /** LIVE — shamil 4. «نقاط القوة والضعف» of the merged item (`ExtendedSynthesisSections`). */
  "shamil-board",
  /**
   * LIVE — shamil 5. Every file-ref chip of section `SHAMIL_FILE_CHIP_SECTION`
   * in a demo's merged item carries it (`AgentSearchViewer`); the engine
   * resolves the FIRST in document order.
   */
  "shamil-file-chip",
  /**
   * Beat only, never framed: the file-ref section popup
   * (`FileRefSectionDialog`) — shamil 5 steps aside while it is open and
   * advances once it is closed again.
   */
  "file-ref-dialog",
] as const;

export type TourAnchorId = (typeof TOUR_ANCHOR_IDS)[number];

// ---------------------------------------------------------------------------
// Advance conditions
// ---------------------------------------------------------------------------

/**
 * Navigation beats already modelled in `stores/chat-store.ts`. Watched through
 * a store subscription rather than a DOM click listener: the anchor node is
 * re-rendered by the very click we care about, so a listener bound to it can
 * miss its own event — a store transition cannot.
 */
export type TourStoreBeat =
  /** `workspaceByConversation[id].openItemId` became non-null. */
  | "wi-open"
  /**
   * `openItemId` became null again (back to the item list). Unused by the
   * five-step script — the last step leaves the workspace entirely, through
   * `onEnter: "return-to-chat"`, instead of asking for the click.
   */
  | "wi-closed"
  /** `focusedReferenceN === 6` — the Act 3 anchor (migration 128). */
  | "reference-6"
  /** The whole pane closed (`isOpen === false`). */
  | "pane-closed";

/**
 * The two beats with no store state behind them. Both are observed on the DOM
 * (MutationObserver + a slow safety poll) — see `useTourDomBeats`.
 */
export type TourDomBeat =
  /** The «عرض المصدر» Radix dialog is mounted and open. */
  | "source-dialog-open"
  /** The «الإحالات» disclosure reports `aria-expanded="true"`. */
  | "crossrefs-expanded"
  /**
   * The file-ref section popup (`[data-tour="file-ref-dialog"]`) is mounted
   * and open. Matched on its own anchor only, never on "some dialog is open".
   * The «البحث الشامل» step 5 hides the tour while it holds (`hideWhile`).
   */
  | "file-ref-dialog-open"
  /**
   * The file-ref popup was seen open during THIS step and is closed again —
   * the user pressed a section chip, read the section, and closed it. What
   * the «البحث الشامل» step 5 advances on (never on the open itself: the
   * next step leaves the pane, so advancing on the open would close the
   * popup before a word of it was read).
   */
  | "file-ref-dialog-dismissed";

export type TourCondition =
  | { readonly kind: "store"; readonly beat: TourStoreBeat }
  | { readonly kind: "dom"; readonly beat: TourDomBeat };

/**
 * Side effect performed once, when a step becomes the active one.
 *
 * `return-to-chat` dismisses the open Radix dialog (the reveal dialog on the
 * original script; on «البحث الشامل», any dialog still open) AND closes the whole
 * workspace pane, so the last step lands on the composer without spending
 * steps asking the user to click «←» then «X». The pane, not just the open
 * item: the composer is a chat-surface anchor and the pane covers the chat
 * below `md`. Dialog first, the pane `DIALOG_SETTLE_MS` later (TourOverlay).
 *
 * The «البحث الشامل» navigation — engine-driven, so the user mostly presses
 * «التالي». Item ids are DERIVED from the conversation's workspace list
 * (`tour-targets.ts`), never hardcoded; an action whose item is not in the
 * list yet waits for it. Each first dismisses an open dialog and, when there
 * was one, waits the same settle gap before touching the pane.
 *   `open-attachment` — open the pane on the attachment's file view.
 *   `show-threads`    — pane open, list mode, «الملفات» → «الخيوط».
 *   `show-plan-card`  — below `md` close the pane (it covers the chat); on
 *                       desktop end full page, so the chat is on screen.
 *   `open-merged`     — open the merged «بحث شامل» item (on desktop the pane
 *                       puts it on full page by itself).
 *   `focus-file-chip` — make sure the merged item is the one open.
 * Scrolling the anchor into view is `useTourAnchor`'s job, for every step.
 */
export type TourEnterAction =
  | "close-source-dialog"
  | "return-to-chat"
  | "open-attachment"
  | "show-threads"
  | "show-plan-card"
  | "open-merged"
  | "focus-file-chip";

/**
 * Which surface the step's anchors live on. Below `md` the workspace is a
 * full-viewport overlay and the chat is completely covered (§7.1), so a
 * `"chat"` step's anchors are still in the DOM with perfectly real rects while
 * being invisible behind the overlay. The engine uses this to refuse to
 * measure them instead of spotlighting a hidden node.
 */
export type TourStage = "chat" | "workspace";

export interface TourStep {
  /** Stable key — used for React keys and the anchor-change signal. */
  readonly key: string;
  /** Act label, shown as small print above the title. */
  readonly act: string;
  /**
   * Anchor(s) this step frames. More than one ⇒ the spotlight frames the
   * union of their rects (step 5 covers both pane exits at once).
   */
  readonly anchors: readonly TourAnchorId[];
  readonly stage: TourStage;
  readonly title: string;
  readonly body: string;
  /** «جرّب اضغط …» — the emphasised do-this line, when the step wants a click. */
  readonly cta?: string;
  /** Small print under the body (e.g. "معطّل في المحادثة التجريبية"). */
  readonly note?: string;
  /**
   * Any of these satisfied ⇒ the step advances by itself. Empty/absent ⇒ a
   * plain «التالي» step.
   */
  readonly advanceWhen?: readonly TourCondition[];
  /**
   * What the stall-guard «التالي» clicks on the user's behalf when the
   * expected transition never happened. Absent ⇒ the button just advances.
   */
  readonly fallbackClick?: TourAnchorId;
  /**
   * `true` ⇒ the stall «التالي» clicks `fallbackClick` and then WAITS for
   * `advanceWhen`, instead of advancing at once — for a step whose condition
   * is on what that click opens (step 5: the popup, read and closed). If the
   * click cannot happen (no anchor, disabled) it advances as usual, so the
   * button is never a dead end. Absent ⇒ click, then advance (`stallAdvances`).
   */
  readonly fallbackWaits?: boolean;
  /**
   * While this DOM beat holds, the tour paints NOTHING — no card, no
   * spotlight — and keeps watching. For a step whose click opens a dialog
   * over its own anchor: the dim panels framing the anchor would cover the
   * dialog's text, and the card (above every Radix layer, z-[80]) could sit on
   * it. The tour root is pointer-events-none, so the dialog's own close
   * controls stay usable.
   */
  readonly hideWhile?: TourDomBeat;
  /** Fired once when this step becomes active. */
  readonly onEnter?: TourEnterAction;
  /**
   * Where the anchor lands when it is scrolled into view. Default `"center"`.
   * `"start"` for a block taller than the screen (a file's «الأقسام», the
   * «الخيوط» stack, the board), so its heading shows rather than its middle —
   * and, when the card then fits neither above nor below it, the card pins to
   * the screen's BOTTOM edge so it does not sit on that heading
   * (`placeCard`'s `pinToBottom`, tour-logic.ts).
   */
  readonly scrollBlock?: "start" | "center";
}

// ---------------------------------------------------------------------------
// The script — 5 steps across 4 acts
//
// Two of the five ask for a click (open the مخرج · open a reference); the rest
// read and advance on «التالي». Anything a step could only *say* rather than
// *show* was folded into the body of a step that shows something.
// ---------------------------------------------------------------------------

const ACT_CHAT = "طبقة المحادثة";
const ACT_WI = "طبقة المخرج";
const ACT_REFS = "المراجع";
const ACT_ATTACHMENTS = "المرفقات";

export const TOUR_STEPS: readonly TourStep[] = [
  // --- Act 1 — طبقة المحادثة (1) ------------------------------------------
  // The old opener spotlighted the thread itself to say «لا جديد هنا» — a whole
  // step spent on the one surface the reader already knows. Cut; this step now
  // carries its point in its first sentence.
  {
    key: "artifact-chip",
    act: ACT_CHAT,
    anchors: ["artifact-chip"],
    stage: "chat",
    title: "الرد مقتطف — والتحليل كامل هنا",
    body: "المحادثة تعرف كيف تستخدمها. الجديد يبدأ من هنا: ما قرأته بالأعلى ملخص مختصر، والتحليل الكامل بمصادره ومراجعه محفوظ كبطاقة مستقلة نسمّيها «مخرج».",
    cta: "جرّب اضغط الزر.",
    advanceWhen: [{ kind: "store", beat: "wi-open" }],
    fallbackClick: "artifact-chip",
  },

  // --- Act 2 — طبقة المخرج (1) --------------------------------------------
  // Absorbed here: the WI-1 badge step (one sentence) and the two-pane-exits
  // step (dropped — «←» and «X» are self-evident, and the last step returns to
  // the list by itself).
  {
    key: "wi-body",
    act: ACT_WI,
    anchors: ["wi-body"],
    stage: "workspace",
    title: "هذا هو المخرج",
    body: "أطول من الرد، ومقسوم بعناوين، وكل رقم بين قوسين داخل النص مرجع حقيقي تستطيع فتحه. ولكل مخرج اسم — WI-1 — وريحان ينادي عليه بنفس الاسم داخل المحادثة.",
  },

  // --- Act 3 — المراجع (2) ------------------------------------------------
  {
    key: "citation-6",
    act: ACT_REFS,
    anchors: ["citation-6"],
    stage: "workspace",
    title: "كل رقم في النص مرجع",
    body: "تفتح المرجع من الرقم نفسه داخل النص، أو من قائمة المراجع أسفل البطاقة.",
    cta: "جرّب اضغط [6].",
    // Two conditions on purpose. The store beat covers a citation click that
    // goes through `openWorkspaceItemAtReference`; the DOM beat covers the
    // in-body marker, which is wired to AgentSearchViewer's LOCAL state and
    // never touches the store — its only observable effect is this dialog.
    advanceWhen: [
      { kind: "store", beat: "reference-6" },
      { kind: "dom", beat: "source-dialog-open" },
    ],
    fallbackClick: "citation-6",
  },
  {
    key: "source-body",
    act: ACT_REFS,
    anchors: ["source-dialog"],
    stage: "workspace",
    title: "المصدر نفسه، بلا إعادة صياغة",
    // Absorbed here: الإحالات, the two exits, and the four source domains — as
    // one sentence each, and deliberately WITHOUT naming a document type. The
    // in-app button's label is derived from the document type (النظام /
    // اللائحة / الدليل / الحكم — `referenceDefiniteType` in ReferencePanel), so
    // naming one here would be contradicted by the screen.
    body: "هنا يظهر القسم الذي استرجعه ريحان من النظام كما هو — وإذا كان المرجع حكمًا قضائيًا يظهر ملخّص الحكم. ومن البطاقة نفسها تفتح «الإحالات» — المواد الأخرى التي يشير إليها النص — أو تنتقل إلى المصدر الرسمي عند الجهة المُصدِرة، أو إلى الوثيقة كاملة داخل مكتبة ريحان.",
  },

  // --- Act 4 — المرفقات (1) -----------------------------------------------
  // The tour ends on the composer, not on مساحة العمل (owner decision
  // 2026-08-16): what a lawyer needs to know is that he can hand ريحان a
  // scanned contract and be read accurately. The workspace collects the output
  // and is visible the whole time; extraction quality is invisible until said.
  {
    key: "composer-add",
    act: ACT_ATTACHMENTS,
    anchors: ["composer-add"],
    // The composer is a CHAT-surface anchor, which is why this step's onEnter
    // closes the workspace pane rather than just the open item: below `md` the
    // pane is a full-viewport overlay and would hide the very thing being
    // spotlighted.
    stage: "chat",
    title: "أرفق ملفًا — وريحان يقرأه",
    body: "من «+» ترفق عقدًا أو مستندًا أو صورة. المرفق يمرّ على تقنية استخراج تستخرج النصوص بدقة عالية — حتى من المستندات الممسوحة ضوئيًا — فيقرأ ريحان محتواه ويعمل عليه معك داخل المحادثة.",
    note: "معطّل في المحادثة التجريبية — متاح في محادثاتك.",
    onEnter: "return-to-chat",
  },
] as const;

export const TOUR_STEP_COUNT = TOUR_STEPS.length;

// ---------------------------------------------------------------------------
// The «البحث الشامل» script — 6 steps across 3 acts (shamil_demo_tour.md)
//
// Runs on «محادثة تجريبية — البحث الشامل» only (`demo_key: "shamil"`), every
// time it is opened, like the original. The chain: the document read as
// sections · the threads drawn between them · the plan of 3 deep searches ·
// the one merged report · the section chips that point back into the
// document · try it with your own file.
//
// The engine walks the user through the pane (`onEnter`): only step 5 asks
// for a click — open section 19, read it, close it — and every other step
// reads and advances on «التالي».
//
// DATA COUPLING — the numbers in this copy are the fixture's, not computed:
//   21 — sections in the attachment's map (WI-1, the decision PDF)
//   7  — angles in the conversation's angle map («الخيوط»)
//   3  — deep searches in the plan card (WI-3/4/5, merged into WI-6)
//   19 — the section whose chip step 5 frames: `SHAMIL_FILE_CHIP_SECTION`,
//        the ONE place it lives — the cta is built from it and
//        `AgentSearchViewer` tags the chips with it.
// Re-segment the file, re-map the angles or re-run the plan, and this copy
// starts lying. The fixture ids themselves live in the backend only
// (`demo_service.py`); this file never sees them.
// ---------------------------------------------------------------------------

/** The section number of the file-ref chip step 5 frames (DATA COUPLING above). */
export const SHAMIL_FILE_CHIP_SECTION = 19;

const ACT_SHAMIL_DOC = "المستند";
const ACT_SHAMIL_SEARCH = "البحث الشامل";
const ACT_SHAMIL_YOURS = "مستندك";

export const SHAMIL_TOUR_STEPS: readonly TourStep[] = [
  // --- المستند (2) ----------------------------------------------------------
  {
    key: "shamil-sections",
    act: ACT_SHAMIL_DOC,
    anchors: ["shamil-sections"],
    stage: "workspace",
    title: "الأقسام",
    body: "قبل أي بحث، قرأ ريحان القرار وقسّمه إلى 21 قسماً: لكل قسم عنوانه، وصفحته، وصاحبه — المدعي أو الهيئة أو الدائرة. وكل ما يقوله ريحان بعد ذلك يُحال إلى قسم بعينه.",
    onEnter: "open-attachment",
    scrollBlock: "start",
  },
  {
    key: "shamil-threads",
    act: ACT_SHAMIL_DOC,
    anchors: ["shamil-threads"],
    stage: "workspace",
    title: "الخيوط",
    body: "ثم ربط ريحان الأقسام ببعضها في 7 خيوط. كل خيط حجّة تقوم على أقسام من القرار: ما يقوّي موقف موكلك وما يضعفه، والأرقام هي الأقسام التي يقوم عليها.",
    onEnter: "show-threads",
    scrollBlock: "start",
  },

  // --- البحث الشامل (2) -----------------------------------------------------
  {
    key: "shamil-plan",
    act: ACT_SHAMIL_SEARCH,
    anchors: ["shamil-plan-card"],
    stage: "chat",
    title: "خطة البحث",
    body: "من الخيوط اقترح ريحان 3 أبحاث عميقة تعمل معاً، كل بحث على زاوية من القضية. وأنت تختار: الخطة كاملة، أو الأوفر، أو بحثاً عادياً.",
    onEnter: "show-plan-card",
  },
  {
    key: "shamil-board",
    act: ACT_SHAMIL_SEARCH,
    anchors: ["shamil-board"],
    stage: "workspace",
    title: "تقرير واحد: نقاط القوة والضعف",
    body: "دمج ريحان الأبحاث الثلاثة في تقرير واحد: نقاط قوتك، ونقاط خصمك وما يجب الرد عليه، وقوة كل وجه. والأبحاث الثلاثة محفوظة أسفل التقرير، تفتح أيّاً منها.",
    onEnter: "open-merged",
    scrollBlock: "start",
  },

  // --- مستندك (2) -----------------------------------------------------------
  {
    key: "shamil-file-chip",
    act: ACT_SHAMIL_YOURS,
    anchors: ["shamil-file-chip"],
    stage: "workspace",
    title: "الربط بمستندك",
    body: "كل رقم بهذا اللون قسم من مستندك أنت، لا من المكتبة. اضغطه ليفتح لك نص القسم كما ورد في القرار.",
    cta: `جرّب اضغط ${SHAMIL_FILE_CHIP_SECTION}.`,
    // The chip opens AgentSearchViewer's LOCAL popup state — no store beat —
    // so the popup's own anchor is the only observable effect. The step ends
    // when the user CLOSES the popup (X, Esc, outside click): press 19, read
    // the section, close it → step 6. While it is open the tour steps aside.
    advanceWhen: [{ kind: "dom", beat: "file-ref-dialog-dismissed" }],
    hideWhile: "file-ref-dialog-open",
    // Stalled: «التالي» opens the popup for the user and the step waits for
    // its close like any other.
    fallbackClick: "shamil-file-chip",
    fallbackWaits: true,
    onEnter: "focus-file-chip",
  },
  {
    key: "shamil-composer",
    act: ACT_SHAMIL_YOURS,
    // The demo's disabled «+» twin (ChatInput's demo bar) — the same anchor
    // the original script ends on.
    anchors: ["composer-add"],
    stage: "chat",
    title: "جرّب بمستندك",
    body: "أرفق حكمك أو أدلتك أو قراراتك من «+»، واطلب بحثاً شاملاً — يقرأها ريحان ويقسّمها ويستخرج خيوطها ثم يبحث فيها.",
    note: "متاح في باقات الاحترافية، والاحترافية بلس، والقصوى.",
    // Leaves the pane for the composer. Step 5 only ends once its popup is
    // closed, so normally there is no dialog left; if one is open anyway
    // (opened mid-step), it goes first and the pane after the settle gap.
    onEnter: "return-to-chat",
  },
] as const;

// ---------------------------------------------------------------------------
// Script selection
// ---------------------------------------------------------------------------

/** One script per demo conversation — keyed by the payload's `demo_key`. */
export type TourScriptKey = DemoKey;

export const TOUR_SCRIPTS: Readonly<Record<TourScriptKey, readonly TourStep[]>> = {
  workspace: TOUR_STEPS,
  shamil: SHAMIL_TOUR_STEPS,
};

/**
 * The anchor whose presence says the demo's chat has painted — the auto-start
 * waits for it. The original script's first anchor is in the chat; the
 * «البحث الشامل» script's first anchor is in the pane, which its own step
 * opens, so it waits for the plan card instead.
 */
export const TOUR_READY_ANCHOR: Readonly<Record<TourScriptKey, TourAnchorId>> = {
  workspace: "artifact-chip",
  shamil: "shamil-plan-card",
};

/** Accessible name of the coach-mark card, per script. */
export const TOUR_ARIA_LABEL: Readonly<Record<TourScriptKey, string>> = {
  workspace: "جولة المخرجات",
  shamil: "جولة البحث الشامل",
};

/**
 * Does the stall «التالي» advance after its fallback click? Yes, except on a
 * `fallbackWaits` step whose click actually happened — that step now waits
 * for its own condition (the popup the click opened, read and closed).
 */
export function stallAdvances(step: TourStep, fallbackClicked: boolean): boolean {
  return !(step.fallbackWaits === true && fallbackClicked);
}

/** The script for a demo key; null (an ordinary conversation) has none. */
export function tourScriptFor(
  key: TourScriptKey | null | undefined,
): readonly TourStep[] | null {
  return key ? TOUR_SCRIPTS[key] : null;
}

// ---------------------------------------------------------------------------
// Chrome copy
// ---------------------------------------------------------------------------

export const TOUR_UI = {
  /** Accessible name of the original script's card — per script: `TOUR_ARIA_LABEL`. */
  ariaLabel: TOUR_ARIA_LABEL.workspace,
  skip: "تخطّي الجولة",
  next: "التالي",
  finish: "تمام، فهمت",
  /** Rendered as «3 / 5» style progress — Western digits, tabular. */
  progress: (current: number, total: number) => `${current} / ${total}`,
  /**
   * Shown instead of a spotlight when the step's anchor is nowhere on screen
   * (wrong layout, item closed by hand, list not rendered). Never a dead end:
   * «التالي» is revealed with it.
   */
  anchorMissing: "لم نجد هذا العنصر على الشاشة الآن — تقدر تكمل الجولة.",
} as const;

/**
 * How long a click-driven step waits for its transition before revealing a
 * «التالي» that performs the transition itself (§5.3). A tour escapable only
 * by reloading is worse than no tour.
 */
export const TOUR_STALL_MS = 8_000;

/**
 * Shorter fuse for the same button when the anchor cannot even be found —
 * there is nothing for the user to click, so waiting the full stall budget
 * only looks broken.
 */
export const TOUR_MISSING_ANCHOR_MS = 2_000;
