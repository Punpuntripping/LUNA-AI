/// <reference types="node" />
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "node:test";

import { ApiError, errorFromBody } from "../../api/errors";
import {
  codeLoginHref,
  emailParams,
  isOtpUnavailable,
  LOGIN_PATH,
  MSG_OTP_PASSWORD_FALLBACK,
  otpRequestOutcome,
  PASSWORD_LOGIN_PATH,
  passwordLoginHref,
} from "../login-routes";

const AUTH_DIR = join(__dirname, "..", "..", "..", "app", "(auth)");

describe("POST /auth/otp/request outcome", () => {
  test("a plain 200 always advances to the code step (never hints the account exists)", () => {
    assert.equal(otpRequestOutcome({}), "sent");
    assert.equal(otpRequestOutcome({ fallback: undefined }), "sent");
  });

  test("`fallback: \"password\"` hands over to the password form", () => {
    assert.equal(otpRequestOutcome({ fallback: "password" }), "fallback");
  });
});

describe("code login switched off (503)", () => {
  test("a 503 from the API is «unavailable» — same outcome as `fallback`", () => {
    assert.equal(isOtpUnavailable(errorFromBody(503, { detail: "الدخول بالرمز غير متاح حالياً — استخدم كلمة المرور" }, null)), true);
  });

  test("wrong code, rate limit, offline and non-API errors are not", () => {
    assert.equal(isOtpUnavailable(errorFromBody(401, { detail: "الرمز غير صحيح أو منتهي الصلاحية" }, null)), false);
    assert.equal(isOtpUnavailable(errorFromBody(429, {}, null)), false);
    assert.equal(isOtpUnavailable(new ApiError({ kind: "network", status: 0, message: "تعذّر" })), false);
    assert.equal(isOtpUnavailable(new Error("503")), false);
    assert.equal(isOtpUnavailable(null), false);
  });
});

describe("login hrefs", () => {
  test("the typed email is carried, trimmed; an empty one is not sent at all", () => {
    assert.deepEqual(emailParams("  a@b.co "), { email: "a@b.co" });
    assert.deepEqual(emailParams("   "), {});
  });

  test("password form: email + the web's fallback notice", () => {
    assert.deepEqual(passwordLoginHref("a@b.co", MSG_OTP_PASSWORD_FALLBACK), {
      pathname: PASSWORD_LOGIN_PATH,
      params: { email: "a@b.co", notice: "تعذّر إرسال رمز الدخول حالياً — سجّل الدخول بكلمة المرور" },
    });
    assert.deepEqual(passwordLoginHref(""), { pathname: PASSWORD_LOGIN_PATH, params: {} });
  });

  test("back to the code login carries the email", () => {
    assert.deepEqual(codeLoginHref("a@b.co"), { pathname: LOGIN_PATH, params: { email: "a@b.co" } });
  });
});

describe("(auth) routes", () => {
  const files = readdirSync(AUTH_DIR);
  const layout = readFileSync(join(AUTH_DIR, "_layout.tsx"), "utf8");

  test("both login paths are real route files", () => {
    assert.ok(files.includes(`${LOGIN_PATH.slice(1)}.tsx`));
    assert.ok(files.includes(`${PASSWORD_LOGIN_PATH.slice(1)}.tsx`));
  });

  test("the code login is the stack anchor — where signed-out users land", () => {
    assert.match(layout, /anchor:\s*"login"/);
    const screens = [...layout.matchAll(/Stack\.Screen name="([^"]+)"/g)].map((m) => m[1]);
    assert.equal(screens[0], "login");
    assert.ok(screens.includes("login-password"));
    // Every declared screen has its file (a stale `otp` entry would warn at runtime).
    for (const name of screens) assert.ok(files.includes(`${name}.tsx`), name);
  });

  test("the code screen offers the password form with the exact label", () => {
    const login = readFileSync(join(AUTH_DIR, "login.tsx"), "utf8");
    assert.ok(login.includes("تسجيل الدخول باستخدام كلمة المرور"));
    assert.ok(login.includes("requestOtp"));
  });
});
