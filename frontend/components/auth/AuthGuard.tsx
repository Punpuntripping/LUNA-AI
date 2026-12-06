"use client";

import { useEffect, useRef } from "react";
import { useRouter, usePathname } from "next/navigation";
import { useAuthStore } from "@/stores/auth-store";
import { useChatStore } from "@/stores/chat-store";
import { useSidebarStore } from "@/stores/sidebar-store";
import { api, conversationsApi, formsApi } from "@/lib/api";
import { consumePendingIntent } from "@/lib/post-login-intent";
import { loginHref } from "@/lib/safe-next";
import { getLastAuthIdentity } from "@/lib/auth-identity";
import { storeClaimedAnswer } from "@/lib/library/ask";
import { readCarryFrom } from "@/lib/library/carry";
import { readLibraryCarryContext } from "@/lib/library/carry-context";
import type { LibraryItemRef } from "@/types";
import { AccountDeletionPendingScreen } from "@/components/auth/AccountDeletionPendingScreen";

interface Props {
  children: React.ReactNode;
}

// Route prefixes that anonymous visitors may view without a session. These
// pages must render for logged-out users — no /login redirect, no
// `return null`. The public share-by-link surface (/blog/{token}) serves an
// immutable snapshot to prospects without an account; /terms + /privacy are
// the public legal pages reached from the login footer; /pricing is the public
// plans page (a pre-signup decision); /audiences is the public «ريحان يستهدف
// مين؟» page; /masking is the public «تقنيع المعرّفات» explainer linked from
// the وضع السرية settings dialog — all reachable before signing up. /about_us
// is the marketing-landing content at an address that does NOT bounce
// authenticated users (the bare "/" does) — their way back to the front door.
// /regulations + /compliance are the public library surfaces (Phase 2) — anon
// searchers land on them from Google, signed-in users may browse freely.
// /compliance is the دليل الخدمات wing — Rayhan's own illustrated guides to the
// most-used government services, published in full and UNGATED (no metering, no
// FullContentGate), which makes it the one library wing an anon visitor sees
// whole. It must render for them: that is the entire point of the surface.
// /judgments is the الأحكام القضائية wing — public and anon-viewable like the
// other library surfaces, but currently `noindex` pending the PDPL
// anonymization audit (a crawler gate, NOT an auth gate — it must still render
// for logged-out visitors who reach it from an internal link or a shared URL).
// NOTE: /cases is the PRIVATE case-workspace route and is a different path — it
// stays out of this list and stays disallowed in app/robots.ts.
// /calculators is the public calculators wing (Phase 3) — free, never gated.
// /circulars is the public التعاميم wing and /forms the public نماذج wing (Phase
// 5 / Phase 3) — anon-viewable SEO surfaces like the others. /vs-chatgpt is the
// «ريحان مقابل ChatGPT» comparison page (inside the عن ريحان menu); /learn is the
// اكتشف hub endpoint (placeholder today, filled by a later phase); /library is
// the المكتبة القانونية hub and now a real public SEO surface — the 38-sector
// browse grid plus /library/{sector} and /library/{sector}/{type} beneath it
// (library_sectors.md). All are public and must render for anon visitors.
// Routes that sit UNDER a public prefix but are private. Checked before the
// prefix list, because the prefix test is a `startsWith` and would otherwise
// swallow them: /library is a public hub, but /library/mine is the authed
// «مكتبتي» shelf — a per-user reading history. Left public it renders for
// anonymous visitors who then watch every shelf call 401.
//
// ⚠ RE-VERIFY THIS PAIR WHENEVER /library GAINS A ROUTE (library_sectors trap
// T2). /library/mine now sits alongside a DYNAMIC `[sector]` sibling. It still
// wins on both axes: Next resolves the static `app/library/mine` segment before
// `app/library/[sector]`, and the exception list below is tested BEFORE the
// public-prefix list, so the shelf keeps its auth gate. A regression on either
// axis renders a per-user shelf to anonymous visitors.
const PRIVATE_EXCEPTIONS = ["/library/mine"] as const;

const PUBLIC_PREFIXES = [
  "/blog",
  "/terms",
  "/privacy",
  "/pricing",
  "/audiences",
  "/masking",
  "/promo-terms",
  "/about_us",
  "/for-lawyers",
  "/vs-chatgpt",
  "/library",
  "/learn",
  "/regulations",
  "/compliance",
  "/calculators",
  "/circulars",
  "/forms",
  "/judgments",
  // The National Day card generator. It is a campaign link handed out cold, so
  // every visitor arrives logged out — without this entry isPublicPath() below
  // returns false and the whole audience lands on /login.
  "/national-day",
  // PWA: `/offline` is the service worker's cached fallback — it must render
  // with no session and no network. The install guide lives at
  // `/about_us/app` — already public via "/about_us"; old `/app` links 308
  // there (next.config.mjs). See .claude/plans/pwa_step1.md.
  "/offline",
  // «نسيت كلمة المرور» — the emailed-code reset. Reachable by someone who cannot
  // log in, so it has to render logged-out. /reset-password is NOT here and
  // needs no entry: it is a server-side redirect to this page (retired link
  // landing) and never renders.
  "/forgot-password",
] as const;

/**
 * Dev-only preview harnesses (`app/dev-preview/*`): they render fixtures with
 * no session and no backend. Empty outside `next dev` — and the routes
 * themselves answer 404 there — so production is unaffected.
 */
const DEV_PUBLIC_PREFIXES: readonly string[] =
  process.env.NODE_ENV === "development" ? ["/dev-preview"] : [];

export function isPublicPath(pathname: string | null): boolean {
  if (!pathname) return false;
  // The marketing landing page is the public front door. Matched exactly — a
  // bare-prefix "/" would swallow every authenticated route.
  if (pathname === "/") return true;
  if (
    DEV_PUBLIC_PREFIXES.some(
      (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
    )
  ) {
    return true;
  }
  // Private routes nested under a public prefix win over the prefix match.
  if (
    PRIVATE_EXCEPTIONS.some(
      (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
    )
  ) {
    return false;
  }
  return PUBLIC_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
}

export function AuthGuard({ children }: Props) {
  const router = useRouter();
  const pathname = usePathname();
  const { user, isAuthenticated, isLoading, loadUser, revalidateSession } =
    useAuthStore();

  const isPublic = isPublicPath(pathname);
  // True once a stored intent or a `/chat?from=` carry has claimed this signed-
  // in session's landing — see the intent consumer below.
  const postLoginHandledRef = useRef(false);

  useEffect(() => {
    loadUser();
  }, [loadUser]);

  // Revalidate the session whenever the tab becomes visible again. While a
  // tab is backgrounded the proactive-refresh timer is throttled/frozen, so
  // the token can expire silently; refreshing on the visibility change
  // catches a dead session before the user acts (e.g. before sending).
  //
  // We listen ONLY to `visibilitychange` — never the window `focus` event.
  // `focus` also fires every time a native dialog (file picker, print,
  // basic-auth prompt) closes and returns focus to the page. That would
  // force a token refresh mid-interaction which races with Supabase's own
  // single-use-refresh-token rotation and spuriously logs the user out.
  // `visibilitychange` does not fire for those dialogs — the tab stays
  // "visible" the whole time — so it is the safe signal.
  useEffect(() => {
    function handleVisible() {
      if (document.visibilityState === "visible") {
        void revalidateSession();
      }
    }
    document.addEventListener("visibilitychange", handleVisible);
    return () => {
      document.removeEventListener("visibilitychange", handleVisible);
    };
  }, [revalidateSession]);

  // Post-login intent: an anonymous visitor triggered a "resume after login"
  // action on a public page → the intent was stashed in sessionStorage → they
  // signed in (email, signup, or the OAuth full-page round-trip — all funnel
  // through an authed render of this guard). This is the ONE consumer for every
  // intent type. ``consumePendingIntent`` clears on read, so re-renders and
  // StrictMode double-effects can't run a flow twice. Best-effort — any failure
  // (revoked token, network) just leaves the user on their default landing.
  //
  //   chat_with_blog      → create a conversation, import the blog, land in chat
  //                         (blog_import plan §D6).
  //                         ⚠ NOTHING STASHES THIS ANY MORE. `ChatWithBlogButton`
  //                         was its only producer and was retired 2026-09-21 —
  //                         it read the blog key from `useParams().token` and
  //                         had rendered `null` on every `/blog/*` URL since the
  //                         segment became `[slug]`. Both reading surfaces now
  //                         use `ChatWithPageCta`, which stashes
  //                         `chat_with_library_item` instead and lands the blog
  //                         in the composer rather than only in the workspace
  //                         pane. This branch stays for the ROLLOVER: an intent
  //                         stashed in a tab opened before the deploy is still
  //                         in localStorage and still valid for `MAX_AGE_MS`.
  //   claim_anon_answer   → claim the full اسأل ريحان answer, stash it for the
  //                         widget, return to the source page (continuity moment).
  //   open_form_in_writer → copy the form into قوالبي, open the writer.
  //   chat_with_library_item
  //                       → create a conversation, stash the library page in the
  //                         chat-store carry slot (plus any question the reader
  //                         had already typed into «اسأل ريحان»), land in chat.
  //                         The POST itself happens in the destination ChatInput's
  //                         drain effect so the page arrives as a composer CHIP —
  //                         which is what makes it ride `attachment_ids` on the
  //                         first message (simple_search_family §8).
  //   /chat?from=<library page>
  //                       → the same carry, for EVERY signup from a library
  //                         document (lib/library/carry.ts): LoginForm and
  //                         /auth/callback turn the page's `?next=` into this
  //                         landing. A stored intent wins — it may carry the
  //                         reader's own question or a claim — so the first one
  //                         to run in a signed-in session owns the landing
  //                         (`postLoginHandledRef`); the email path consumes
  //                         the intent on /login a moment BEFORE LoginForm's
  //                         push reaches /chat?from=…, and must not carry twice.
  //
  // Both library branches also set the screen-only greeting
  // («اش بتسأل عن هذا الحكم: …») for the new conversation.
  useEffect(() => {
    if (!isAuthenticated) postLoginHandledRef.current = false;
  }, [isAuthenticated]);

  useEffect(() => {
    if (isLoading || !isAuthenticated) return;

    async function startLibraryChat(
      ref: LibraryItemRef,
      question: string | null,
    ): Promise<void> {
      const created = await conversationsApi.create({ case_id: null });
      const newId = created.conversation.conversation_id;
      const chat = useChatStore.getState();
      chat.setPendingLibraryRefs([ref]);
      // The question they had already typed into «اسأل ريحان» before the
      // signup wall, drained by the destination ChatInput on mount. Set only
      // when there is one — the slot is otherwise the new-chat handoff's.
      const draft = (question ?? "").trim();
      if (draft) chat.setPendingComposerDraft(draft);
      // Title + court come from the page the reader was on, when it left them.
      const ctx = readLibraryCarryContext({ pageType: ref.pageType, pageId: ref.pageId });
      chat.setLibraryGreeting({
        conversationId: newId,
        pageType: ref.pageType,
        pageId: ref.pageId,
        title: ref.title ?? ctx?.title ?? null,
        source: ctx?.source ?? null,
      });
      useSidebarStore.getState().setSelectedConversation(newId);
      router.replace(`/chat/${newId}`);
    }

    const intent = consumePendingIntent();
    if (!intent) {
      if (pathname !== "/chat" || postLoginHandledRef.current) return;
      const carry = readCarryFrom(window.location.search);
      if (!carry) return;
      postLoginHandledRef.current = true;
      // The page's own context, matched on its path — a blog page's id may be
      // a share token the path alone cannot give.
      const ctx = readLibraryCarryContext({ path: carry.path });
      void startLibraryChat(
        {
          pageType: ctx?.pageType ?? carry.pageType,
          pageId: ctx?.pageId ?? carry.pageId,
          title: ctx?.title ?? null,
        },
        null,
      ).catch(() => {
        // No conversation — put the reader back on the page they came from
        // rather than an empty /chat.
        router.replace(carry.path);
      });
      return;
    }
    postLoginHandledRef.current = true;
    void (async () => {
      try {
        if (intent.type === "chat_with_blog") {
          const created = await conversationsApi.create({ case_id: null });
          const newId = created.conversation.conversation_id;
          await api.createBlogItem(newId, intent.token);
          useSidebarStore.getState().setSelectedConversation(newId);
          router.replace(`/chat/${newId}`);
        } else if (intent.type === "claim_anon_answer") {
          const claimed = await api.claimAnonAnswer(
            intent.question_id,
            intent.session_key,
          );
          storeClaimedAnswer(claimed);
          router.replace(intent.return_to);
        } else if (intent.type === "open_form_in_writer") {
          const template = await formsApi.openInWriter(intent.slug);
          router.replace(`/templates/${template.template_id}`);
        } else if (intent.type === "chat_with_library_item") {
          await startLibraryChat(
            {
              pageType: intent.page_type,
              pageId: intent.page_id,
              title: intent.title,
            },
            intent.question ?? null,
          );
        }
      } catch {
        // Dropped silently — the default post-login landing takes over.
      }
    })();
    // `pathname` re-runs this on the /login → /chat?from=… hop of the email
    // path; a run with nothing stored and no `from` is two storage reads.
  }, [isLoading, isAuthenticated, router, pathname]);

  useEffect(() => {
    if (isLoading) return;
    // Logged-in users hitting the login screen OR the marketing landing page
    // belong in the app — send them to /chat (their real home). This runs
    // BEFORE the public-page early-return below so the landing ("/") bounces
    // authenticated visitors even though it's a public path for anon.
    if (isAuthenticated && (pathname === "/login" || pathname === "/")) {
      router.replace("/chat");
      return;
    }
    // Other public pages (/blog, /terms, /privacy, /pricing) never redirect —
    // anon visitors must see them, and logged-in users may browse them freely.
    if (isPublic) return;
    if (!isAuthenticated && pathname !== "/login") {
      // Carry the page as `?next=` so signing (back) in returns the user here
      // instead of the hardcoded /chat. Covers both a session dying under a
      // signed-in user and an anonymous visitor opening a deep link into the
      // app. `loginHref` validates via safeNext — an unlisted path degrades to
      // a plain /login, exactly today's behaviour.
      //
      // `identity` scopes that return-to to the account whose session just
      // died, so a DIFFERENT account signing in is not dropped onto this
      // user's page. Null for the anonymous deep-link case — nobody was signed
      // in, there is no identity to match, and `next` is honoured as before.
      router.replace(
        loginHref(pathname ? `${pathname}${window.location.search}` : "", {
          identity: getLastAuthIdentity(),
        }),
      );
    }
  }, [isLoading, isAuthenticated, pathname, router, isPublic]);

  // Public pages render immediately for everyone (logged-in or anon) without
  // waiting on the session probe or gating on auth state.
  if (isPublic) {
    // Exception: an authenticated visitor on the landing ("/") is mid-bounce
    // to /chat (effect above) — don't flash the marketing page at them.
    if (pathname === "/" && !isLoading && isAuthenticated) {
      return null;
    }
    return <>{children}</>;
  }

  if (isLoading) {
    return (
      <div className="flex h-dvh items-center justify-center gap-3">
        <div className="h-8 w-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
        <span className="text-sm text-muted-foreground">
          جارٍ تحميل الجلسة...
        </span>
      </div>
    );
  }

  // Account inside the 30-day deletion grace period: every data route 403s
  // server-side, so the app is replaced by a restore-or-logout screen. Public
  // pages already returned above — a pending user may still browse /pricing,
  // /blog, etc.
  if (isAuthenticated && user?.deletion_pending && !isPublic) {
    return <AccountDeletionPendingScreen />;
  }

  if (!isAuthenticated && pathname !== "/login") {
    return null;
  }

  return <>{children}</>;
}
