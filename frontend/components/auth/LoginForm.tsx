"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { z } from "zod";
import { Loader2 } from "lucide-react";
import { useAuthStore } from "@/stores/auth-store";
import { ApiClientError } from "@/lib/api";
import { supabase } from "@/lib/supabase";
import { LEGAL_VERSION, LEGAL_ROUTES } from "@/lib/legal";
import {
  DEFAULT_NEXT,
  IDENTITY_PARAM,
  isIdentityTag,
  nextForIdentity,
  safeNext,
} from "@/lib/safe-next";
// The "G" mark moved to the shared quick-signup module so the gate surfaces
// and this form render the identical logo.
import { GoogleIcon } from "@/components/auth/GoogleQuickSignup";
import { AppleIcon } from "@/components/auth/AppleIcon";
import { carryLanding } from "@/lib/library/carry";
import { PasswordInput } from "@/components/ui/password-input";
import { EmailOtpLogin } from "@/components/auth/EmailOtpLogin";
import { flushAnalytics, track } from "@/lib/analytics/client";
import {
  applyEmailOtpFlagFromUrl,
  isEmailOtpEnabled,
} from "@/lib/feature-flags";

// -----------------------------------------------
// Zod schemas with Arabic error messages
// -----------------------------------------------

const loginSchema = z.object({
  email: z
    .string()
    .min(1, "البريد الإلكتروني مطلوب")
    .email("صيغة البريد الإلكتروني غير صحيحة"),
  password: z
    .string()
    .min(1, "كلمة المرور مطلوبة")
    .min(8, "كلمة المرور يجب أن تحتوي على 8 أحرف على الأقل"),
});

const registerSchema = loginSchema.extend({
  full_name_ar: z.string().min(1, "الاسم الكامل مطلوب"),
});

type LoginFormData = z.infer<typeof loginSchema>;
type RegisterFormData = z.infer<typeof registerSchema>;

// Both buttons run the same Supabase OAuth round trip through /auth/callback.
type OAuthProvider = "google" | "apple";
const OAUTH_NAME: Record<OAuthProvider, string> = {
  google: "Google",
  apple: "Apple",
};
const oauthErrorMessage = (provider: OAuthProvider) =>
  `تعذّر تسجيل الدخول عبر ${OAUTH_NAME[provider]}. حاول مرة أخرى.`;

// /auth/callback reports a provider failure as a bare `?error=oauth`, without
// saying which provider. The button that started the round trip notes it here
// so the message names the right one. A PKCE round trip has to finish in the
// browser that started it anyway, so this tab's sessionStorage is the right
// scope. Storage can throw (Safari private mode); Google is the fallback.
const OAUTH_PROVIDER_KEY = "rayhan.oauth_provider";
function rememberOAuthProvider(provider: OAuthProvider): void {
  try {
    sessionStorage.setItem(OAUTH_PROVIDER_KEY, provider);
  } catch {
    /* storage unavailable: the error message falls back to Google */
  }
}
function recallOAuthProvider(): OAuthProvider {
  try {
    return sessionStorage.getItem(OAUTH_PROVIDER_KEY) === "apple"
      ? "apple"
      : "google";
  } catch {
    return "google";
  }
}

// -----------------------------------------------
// Component
// -----------------------------------------------

export function LoginForm() {
  const router = useRouter();
  const { login, register } = useAuthStore();

  const [mode, setMode] = useState<"login" | "register">("login");
  const [isSubmitting, setIsSubmitting] = useState(false);
  // Which OAuth button is waiting on its redirect (null = neither).
  const [oauthLoading, setOauthLoading] = useState<OAuthProvider | null>(null);
  const isOAuthLoading = oauthLoading !== null;
  const [serverError, setServerError] = useState<string | null>(null);
  // Neutral, non-destructive message (e.g. an email link that could not be
  // exchanged here). Deliberately separate from serverError — it is not a
  // failure the visitor caused and must not render in the red box.
  const [notice, setNotice] = useState<string | null>(null);
  // The password was right but the email is not confirmed yet: the visitor has
  // a step left, nothing to correct, so it stays out of the red box too.
  const [warning, setWarning] = useState<string | null>(null);
  // Raw `?next=` as it arrived; validated on every read via safeNext().
  const [nextParam, setNextParam] = useState<string | null>(null);
  // `?u=` — the account the `next` above was minted for, when an eject path
  // stamped one. Present ⇒ `next` is honoured only if THAT account is the one
  // that signs in here; see IDENTITY_PARAM in lib/safe-next.
  const [identityParam, setIdentityParam] = useState<string | null>(null);
  const [registrationSuccess, setRegistrationSuccess] = useState(false);
  // Option B consent: registration is blocked until this is checked.
  const [agreedToTerms, setAgreedToTerms] = useState(false);
  // Marketing consent: optional, default OFF — never blocks registration.
  // PDPL Art. 25 wants prior, specific consent; a pre-ticked box is neither
  // (migration 167). Google OAuth sends no key at all, which now means no.
  const [marketingOptIn, setMarketingOptIn] = useState(false);
  // «الدخول برمز عبر البريد» (email_otp_login.md Phase A). Device flag only —
  // read in an effect so the server render and a flag-off device stay
  // byte-identical to the plain password card.
  const [otpEnabled, setOtpEnabled] = useState(false);
  const [showOtp, setShowOtp] = useState(false);

  // `?otp=1|0` sets/clears the device flag, then leaves the address bar.
  // Declared BEFORE the query-reading effect below so it runs first and that
  // effect's own replaceState (the OAuth-error path) never sees `otp`.
  useEffect(() => {
    applyEmailOtpFlagFromUrl();
    setOtpEnabled(isEmailOtpEnabled());
  }, []);

  // Read every query parameter this form understands, once, on mount.
  //
  // NOT useSearchParams(): app/login/page.tsx is a server component, and the
  // hook would force the route into client rendering and fail `next build`
  // with "useSearchParams() should be wrapped in a suspense boundary"
  // (anon_conversion_popup.md §7.6 / trap T2). window.location.search inside
  // an effect is the file's existing idiom and needs no Suspense boundary.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);

    // Return-to-page target (§7.2).
    const rawNext = params.get("next");
    if (rawNext) setNextParam(rawNext);

    // Identity the target was minted for. Shape-checked here so a junk value
    // is never re-echoed through the Google round trip below.
    const rawIdentity = params.get(IDENTITY_PARAM);
    if (isIdentityTag(rawIdentity)) setIdentityParam(rawIdentity);

    // «ابدأ الآن» promises signup, so open the form already on signup (§7.7).
    if (params.get("mode") === "register") setMode("register");

    // The email-confirmation link could not be exchanged: expired, already
    // used, or opened in a different browser than the one that signed up (PKCE
    // code_verifier is per-browser). /auth/callback cannot tell which — the
    // reason arrives in the URL fragment, which never reaches a route handler
    // (§7.4 / T1b) — so the copy names no cause. Not an error, not the Google
    // message.
    if (params.get("notice") === "verify_elsewhere") {
      setNotice("تم تأكيد بريدك. سجّل الدخول للمتابعة.");
      // Also the shape of a GOOGLE round trip whose PKCE verifier was lost —
      // e.g. started in X's in-app browser and finished in Safari. The callback
      // cannot tell the two apart, so neither can this event.
      track("login_failed", { method: "callback", reason: "verify_elsewhere" });
    }

    // Surface OAuth failures redirected back from /auth/callback?error=oauth.
    if (params.get("error") === "oauth") {
      const provider = recallOAuthProvider();
      track("login_failed", { method: provider, reason: "oauth_callback" });
      setServerError(oauthErrorMessage(provider));
      // Drop the error from the address bar but keep `next` — and the `u` that
      // scopes it, or a reload would silently un-scope the return-to and hand
      // it to whichever account retries.
      const keep = safeNext(rawNext);
      const keepIdentity =
        keep !== DEFAULT_NEXT && isIdentityTag(rawIdentity)
          ? `&${IDENTITY_PARAM}=${encodeURIComponent(rawIdentity)}`
          : "";
      window.history.replaceState(
        null,
        "",
        keep === DEFAULT_NEXT
          ? window.location.pathname
          : `${window.location.pathname}?next=${encodeURIComponent(keep)}${keepIdentity}`,
      );
    }
  }, []);

  // Field values
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullNameAr, setFullNameAr] = useState("");

  // Field errors
  const [errors, setErrors] = useState<Record<string, string>>({});

  // Where a successful sign-in lands. Allowlisted on every read (trap T3), so
  // a hostile or stale `next` silently degrades to today's /chat.
  const nextTarget = safeNext(nextParam);
  /** The same value, but undefined when it is just the default — keeps a dead
   *  `?next=/chat` off the OAuth and confirmation-email URLs. */
  const returnTo = nextTarget === DEFAULT_NEXT ? undefined : nextTarget;

  /**
   * Where THIS sign-in actually lands.
   *
   * Resolved after the session exists rather than at render, because a `?u=`
   * stamped by an eject path can only be judged against the account that has
   * just arrived. Without a `u` this is `nextTarget` unchanged — no extra work
   * and no behaviour change for the anonymous funnel.
   */
  const resolveLanding = async (): Promise<string> => {
    // Unscoped = an anonymous CTA. From a library document that now means a
    // new conversation carrying the page, not the page (lib/library/carry).
    if (!identityParam) return carryLanding(nextTarget);
    const { data } = await supabase.auth.getSession();
    return nextForIdentity(
      nextParam,
      identityParam,
      data.session?.user?.id ?? null,
    );
  };

  const toggleMode = () => {
    setMode((prev) => (prev === "login" ? "register" : "login"));
    setErrors({});
    setServerError(null);
    setWarning(null);
    setNotice(null);
    setRegistrationSuccess(false);
    setAgreedToTerms(false);
    setMarketingOptIn(true);
  };

  /** Names of the fields that failed; empty = valid. */
  const validate = (): string[] => {
    const schema = mode === "login" ? loginSchema : registerSchema;
    const data =
      mode === "login"
        ? { email, password }
        : { email, password, full_name_ar: fullNameAr };

    const result = schema.safeParse(data);

    if (!result.success) {
      const fieldErrors: Record<string, string> = {};
      for (const issue of result.error.issues) {
        const field = issue.path[0] as string;
        if (!fieldErrors[field]) {
          fieldErrors[field] = issue.message;
        }
      }
      // Surface the consent error alongside any field errors (option B).
      if (mode === "register" && !agreedToTerms) {
        fieldErrors.terms = "يجب الموافقة على الشروط وسياسة الخصوصية";
      }
      setErrors(fieldErrors);
      return Object.keys(fieldErrors);
    }

    // Schema passed — still block registration without consent.
    if (mode === "register" && !agreedToTerms) {
      setErrors({ terms: "يجب الموافقة على الشروط وسياسة الخصوصية" });
      return ["terms"];
    }

    setErrors({});
    return [];
  };

  const showAuthFailure = (err: unknown, attempted: "login" | "register") => {
    track("login_failed", {
      method: "password",
      mode: attempted,
      ...(err instanceof ApiClientError
        ? { reason: "server", status: err.status, code: err.code }
        : { reason: "unexpected" }),
    });
    if (!(err instanceof ApiClientError)) {
      setServerError("حدث خطأ غير متوقع. حاول مرة أخرى.");
    } else if (err.code === "AUTH_EMAIL_NOT_CONFIRMED") {
      setWarning(err.message);
    } else {
      setServerError(err.message);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setServerError(null);
    setWarning(null);

    track("login_submitted", { method: "password", mode });
    const invalid = validate();
    if (invalid.length > 0) {
      // Field NAMES only — never a value.
      track("login_failed", {
        method: "password",
        mode,
        reason: "validation",
        fields: invalid.join(","),
      });
      return;
    }

    setIsSubmitting(true);

    try {
      if (mode === "login") {
        await login(email, password);
        track("login_succeeded", { method: "password", mode });
        router.push(await resolveLanding());
      } else {
        const { needsVerification } = await register(
          email,
          password,
          fullNameAr,
          LEGAL_VERSION,
          marketingOptIn,
          // A registration creates an account that by definition is NOT the one
          // the `next` was minted for, so a scoped return-to is dropped before
          // it can ride into the confirmation email and outlive this page. An
          // unscoped one — the anonymous reader converting off a library page —
          // is passed through untouched, which is the funnel this parameter
          // exists for.
          identityParam ? undefined : returnTo,
        );
        track("login_succeeded", {
          method: "password",
          mode,
          needs_verification: needsVerification,
        });
        if (needsVerification) {
          setRegistrationSuccess(true);
        } else {
          router.push(await resolveLanding());
        }
      }
    } catch (err) {
      showAuthFailure(err, mode);
    } finally {
      setIsSubmitting(false);
    }
  };

  // «أكّدت بريدي» on the after-signup screen. Signs in with what was just typed,
  // so an unconfirmed visitor is told so here and keeps this screen, instead of
  // being sent to the login form to fail there.
  const handleConfirmedSignIn = async () => {
    setServerError(null);
    setWarning(null);
    track("login_submitted", { method: "password", mode: "login" });
    setIsSubmitting(true);

    try {
      await login(email, password);
      track("login_succeeded", { method: "password", mode: "login" });
      router.push(await resolveLanding());
    } catch (err) {
      showAuthFailure(err, "login");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleOAuthSignIn = async (provider: OAuthProvider) => {
    setServerError(null);
    setWarning(null);
    track("login_submitted", { method: provider, mode });

    // In register mode the checkbox gates Google and Apple too (both create
    // the account on first sign-in). The always-visible fine print under the
    // buttons covers the login-mode / first-time path by action.
    if (mode === "register" && !agreedToTerms) {
      setErrors({ terms: "يجب الموافقة على الشروط وسياسة الخصوصية" });
      track("login_failed", {
        method: provider,
        mode,
        reason: "validation",
        fields: "terms",
      });
      return;
    }

    // The page is about to navigate to the provider; send now rather than
    // trust the departure flush inside an in-app webview.
    flushAnalytics();
    rememberOAuthProvider(provider);
    setOauthLoading(provider);

    const { error } = await supabase.auth.signInWithOAuth({
      provider,
      options: {
        // `next` rides through Google and back into /auth/callback, which
        // re-validates it before redirecting (§7.2 path B).
        //
        // `u` rides with it, because "sign in with Google as a different
        // account" is the very shape this scoping exists to catch — and the
        // callback is the only place that learns the resulting uid. Without it
        // the OAuth path would stay the one un-scoped way back onto a stranger's
        // page.
        redirectTo: `${window.location.origin}/auth/callback${
          returnTo
            ? `?next=${encodeURIComponent(returnTo)}${
                identityParam
                  ? `&${IDENTITY_PARAM}=${encodeURIComponent(identityParam)}`
                  : ""
              }`
            : ""
        }`,
      },
    });

    // On success the browser navigates away to the provider — this only runs
    // on failure (e.g. provider misconfigured), so re-enable the buttons.
    if (error) {
      track("login_failed", { method: provider, mode, reason: "oauth_init" });
      setServerError(oauthErrorMessage(provider));
      setOauthLoading(null);
    }
  };

  // Email-code sign-in replaces the password card. Login mode only — the link
  // to it is never rendered in register mode. Lands exactly where a password
  // login would (resolveLanding: safe `next` + the `u` identity scoping).
  if (otpEnabled && showOtp && mode === "login") {
    return (
      <EmailOtpLogin
        initialEmail={email}
        onSuccess={async () => {
          router.push(await resolveLanding());
        }}
        onBack={(otpEmail) => {
          if (otpEmail) setEmail(otpEmail);
          setShowOtp(false);
          setServerError(null);
          setNotice(null);
        }}
        // Codes cannot be emailed right now (owner answer 2, 2026-10-12):
        // say so and land on the password card with the email filled in —
        // never a silent wait for a code that will not come.
        onPasswordFallback={(otpEmail) => {
          if (otpEmail) setEmail(otpEmail);
          setShowOtp(false);
          setServerError(null);
          setNotice("تعذّر إرسال رمز الدخول حالياً — سجّل الدخول بكلمة المرور");
        }}
      />
    );
  }

  const authMessages = (
    <>
      {warning && (
        <div className="rounded-md bg-warning border border-warning-fg/25 p-3 text-sm text-warning-fg">
          {warning}
        </div>
      )}
      {serverError && (
        <div className="rounded-md bg-destructive/10 border border-destructive/20 p-3 text-sm text-destructive">
          {serverError}
        </div>
      )}
    </>
  );

  // Registration success message
  if (registrationSuccess) {
    return (
      <div className="rounded-lg border border-border bg-card p-6 text-center space-y-4">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-success">
          <svg
            className="h-6 w-6 text-success-fg"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M5 13l4 4L19 7"
            />
          </svg>
        </div>
        <h3 className="text-lg font-semibold text-foreground">
          تم إنشاء الحساب بنجاح
        </h3>
        <p className="text-sm text-muted-foreground">
          تم إرسال رابط التحقق إلى بريدك الإلكتروني. يرجى تأكيد بريدك الإلكتروني ثم تسجيل الدخول.
        </p>
        {authMessages}
        <button
          type="button"
          onClick={handleConfirmedSignIn}
          disabled={isSubmitting}
          className="inline-flex items-center justify-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
        >
          {isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
          أكّدت بريدي
        </button>
        <div>
          <button
            type="button"
            onClick={() => {
              setMode("login");
              setRegistrationSuccess(false);
              setServerError(null);
              setWarning(null);
            }}
            className="text-sm text-muted-foreground transition-colors hover:text-foreground hover:underline"
          >
            العودة إلى تسجيل الدخول
          </button>
        </div>
      </div>
    );
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-6" noValidate>
      <div className="rounded-lg border border-border bg-card p-6 space-y-4">
        {/* Informational notice (e.g. «تم تأكيد بريدك») — neutral styling on
            purpose: nothing went wrong for the visitor here. */}
        {notice && (
          <div className="rounded-md bg-primary/5 border border-primary/20 p-3 text-sm text-foreground">
            {notice}
          </div>
        )}

        {authMessages}

        {/* Full Name — register only */}
        {mode === "register" && (
          <div className="space-y-2">
            <label
              htmlFor="full_name_ar"
              className="block text-sm font-medium text-foreground"
            >
              الاسم الكامل
            </label>
            <input
              id="full_name_ar"
              type="text"
              value={fullNameAr}
              onChange={(e) => setFullNameAr(e.target.value)}
              placeholder="أدخل اسمك الكامل"
              className={`w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring focus:border-transparent transition-colors ${
                errors.full_name_ar ? "border-destructive" : "border-input"
              }`}
              dir="rtl"
            />
            {errors.full_name_ar && (
              <p className="text-xs text-destructive">{errors.full_name_ar}</p>
            )}
          </div>
        )}

        {/* Email */}
        <div className="space-y-2">
          <label
            htmlFor="email"
            className="block text-sm font-medium text-foreground"
          >
            البريد الإلكتروني
          </label>
          <input
            id="email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="example@email.com"
            className={`w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring focus:border-transparent transition-colors ${
              errors.email ? "border-destructive" : "border-input"
            }`}
            dir="ltr"
            autoComplete="email"
          />
          {errors.email && (
            <p className="text-xs text-destructive">{errors.email}</p>
          )}
        </div>

        {/* Password */}
        <PasswordInput
          id="password"
          label="كلمة المرور"
          value={password}
          onChange={setPassword}
          autoComplete={mode === "login" ? "current-password" : "new-password"}
          error={errors.password}
          labelAction={
            /* Login only: in register mode there is no password to have
               forgotten, and offering a reset there reads as an error. */
            mode === "login" ? (
              <Link
                href="/forgot-password"
                className="text-xs text-muted-foreground transition-colors hover:text-foreground hover:underline"
                data-testid="forgot-password-link"
              >
                نسيت كلمة المرور؟
              </Link>
            ) : undefined
          }
        />

        {/* Terms consent (option B) — register only */}
        {mode === "register" && (
          <div className="space-y-2">
            {/* The links must NOT be nested inside the <label>: an <a> inside a
                <label> is invalid HTML and the label hijacks the click, so the
                anchors don't navigate. Keep only the checkbox + "أوافق على" in
                the label; render the two links as plain siblings. */}
            <div className="flex items-start gap-2 text-sm text-foreground">
              <input
                id="agree_terms"
                type="checkbox"
                checked={agreedToTerms}
                onChange={(e) => {
                  setAgreedToTerms(e.target.checked);
                  if (e.target.checked && errors.terms) {
                    setErrors((prev) => {
                      const next = { ...prev };
                      delete next.terms;
                      return next;
                    });
                  }
                }}
                data-testid="register-terms-checkbox"
                className="mt-0.5 h-4 w-4 shrink-0 rounded border-input accent-primary focus:outline-none focus:ring-2 focus:ring-ring"
              />
              <span className="leading-relaxed">
                <label htmlFor="agree_terms" className="cursor-pointer">
                  أوافق على
                </label>{" "}
                <Link
                  href={LEGAL_ROUTES.terms}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium text-primary hover:text-primary/80 transition-colors"
                >
                  الشروط والأحكام
                </Link>{" "}
                و{" "}
                <Link
                  href={LEGAL_ROUTES.privacy}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium text-primary hover:text-primary/80 transition-colors"
                >
                  سياسة الخصوصية
                </Link>
              </span>
            </div>
            {errors.terms && (
              <p className="text-xs text-destructive">{errors.terms}</p>
            )}

            {/* Marketing consent — optional, default unchecked, never blocks. */}
            <div className="flex items-start gap-2 text-sm text-foreground">
              <input
                id="marketing_opt_in"
                type="checkbox"
                checked={marketingOptIn}
                onChange={(e) => setMarketingOptIn(e.target.checked)}
                data-testid="register-marketing-checkbox"
                className="mt-0.5 h-4 w-4 shrink-0 rounded border-input accent-primary focus:outline-none focus:ring-2 focus:ring-ring"
              />
              <label
                htmlFor="marketing_opt_in"
                className="cursor-pointer leading-relaxed"
              >
                أوافق على استلام محتوى ترويجي وتحديثات عبر البريد الإلكتروني
              </label>
            </div>
          </div>
        )}

        {/* Submit button */}
        <button
          type="submit"
          disabled={
            isSubmitting ||
            isOAuthLoading ||
            (mode === "register" && !agreedToTerms)
          }
          className="w-full flex items-center justify-center gap-2 rounded-md bg-primary px-4 py-2.5 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
        >
          {isSubmitting && <Loader2 className="h-4 w-4 animate-spin" />}
          {mode === "login" ? "تسجيل الدخول" : "إنشاء حساب"}
        </button>

        {/* Email-code alternative — flag-gated, login mode only. Absent
            entirely when the flag is off, so that render is unchanged. */}
        {otpEnabled && mode === "login" && (
          <div className="text-center">
            <button
              type="button"
              onClick={() => {
                setShowOtp(true);
                setErrors({});
                setServerError(null);
                setWarning(null);
                setNotice(null);
              }}
              disabled={isSubmitting || isOAuthLoading}
              className="min-h-11 px-2 text-sm font-medium text-primary hover:text-primary/80 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
              data-testid="email-otp-link"
            >
              الدخول برمز عبر البريد
            </button>
          </div>
        )}

        {/* Divider */}
        <div className="flex items-center gap-3">
          <div className="h-px flex-1 bg-border" />
          <span className="text-xs text-muted-foreground">أو</span>
          <div className="h-px flex-1 bg-border" />
        </div>

        {/* Google sign-in */}
        <button
          type="button"
          onClick={() => handleOAuthSignIn("google")}
          disabled={isSubmitting || isOAuthLoading}
          className="w-full flex items-center justify-center gap-2 rounded-md border border-input bg-background px-4 py-2.5 text-sm font-medium text-foreground hover:bg-accent disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
        >
          {oauthLoading === "google" ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <GoogleIcon />
          )}
          المتابعة مع Google
        </button>

        {/* Apple sign-in — same round trip and the same bordered style. */}
        <button
          type="button"
          onClick={() => handleOAuthSignIn("apple")}
          disabled={isSubmitting || isOAuthLoading}
          className="w-full flex items-center justify-center gap-2 rounded-md border border-input bg-background px-4 py-2.5 text-sm font-medium text-foreground hover:bg-accent disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          data-testid="apple-signin"
        >
          {oauthLoading === "apple" ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <AppleIcon />
          )}
          المتابعة مع Apple
        </button>

        {/* OAuth consent fine-print — always visible (covers a first-time
            Google or Apple sign-in, which auto-creates an account, in both
            modes). */}
        <p className="text-center text-xs leading-relaxed text-muted-foreground">
          بالمتابعة عبر Google أو Apple، فإنك توافق على{" "}
          <Link
            href={LEGAL_ROUTES.terms}
            target="_blank"
            rel="noopener noreferrer"
            className="underline hover:text-foreground transition-colors"
          >
            الشروط والأحكام
          </Link>{" "}
          و{" "}
          <Link
            href={LEGAL_ROUTES.privacy}
            target="_blank"
            rel="noopener noreferrer"
            className="underline hover:text-foreground transition-colors"
          >
            سياسة الخصوصية
          </Link>
          .
        </p>
      </div>

      {/* Toggle mode */}
      <div className="text-center text-sm text-muted-foreground">
        {mode === "login" ? (
          <>
            ليس لديك حساب؟{" "}
            <button
              type="button"
              onClick={toggleMode}
              className="font-medium text-primary hover:text-primary/80 transition-colors"
            >
              إنشاء حساب جديد
            </button>
          </>
        ) : (
          <>
            لديك حساب بالفعل؟{" "}
            <button
              type="button"
              onClick={toggleMode}
              className="font-medium text-primary hover:text-primary/80 transition-colors"
            >
              تسجيل الدخول
            </button>
          </>
        )}
      </div>
    </form>
  );
}
