import type { OtpRequestResponse } from "@contracts";

import { ApiError } from "../api/errors";

// Signed-out routing. The email code is the PRIMARY login (owner request — the
// web still hides it behind a device flag): `/login` is the code screen and the
// (auth) stack's anchor, so the guard, a forced sign-out and every «back» land
// on it. The password form is the secondary route, pushed on top of it.

export const LOGIN_PATH = "/login";
export const PASSWORD_LOGIN_PATH = "/login-password";

/** Web LoginForm's `onPasswordFallback` notice, copied. */
export const MSG_OTP_PASSWORD_FALLBACK = "تعذّر إرسال رمز الدخول حالياً — سجّل الدخول بكلمة المرور";

/** `fallback: "password"` = no code will reach ANYONE right now (kill switch,
 *  daily cap, mail path failing). Global, so acting on it leaks nothing about
 *  the address. Anything else is "sent" — even for an unknown email. */
export function otpRequestOutcome(res: Pick<OtpRequestResponse, "fallback">): "sent" | "fallback" {
  return res.fallback === "password" ? "fallback" : "sent";
}

/** 503 from /otp/request or /otp/verify = code login switched off (a backend
 *  predating `fallback`, or turned off between request and verify). Same
 *  outcome as `fallback` — web EmailOtpLogin `failReason` → "unavailable". */
export function isOtpUnavailable(err: unknown): boolean {
  return err instanceof ApiError && err.kind === "http" && err.status === 503;
}

/** `{ email }` only when one was typed — an empty param would prefill "". */
export function emailParams(email: string): { email?: string } {
  const trimmed = email.trim();
  return trimmed ? { email: trimmed } : {};
}

export function passwordLoginHref(email: string, notice?: string) {
  return {
    pathname: PASSWORD_LOGIN_PATH,
    params: { ...emailParams(email), ...(notice ? { notice } : {}) },
  } as const;
}

export function codeLoginHref(email: string) {
  return { pathname: LOGIN_PATH, params: emailParams(email) } as const;
}
