import { NextResponse } from "next/server";

/**
 * Where the Rayhan app (Android + iPhone) starts a Google / Apple sign-in.
 *
 * On iPhone the in-app sign-in window first shows a system alert naming the
 * site it opens on («يريد "ريحان" استخدام "…" لتسجيل الدخول»). The app used to
 * open Supabase's /authorize directly, so the alert said "supabase.co".
 * Opening this page instead makes it say "rayhanai.com". This route only
 * forwards to Supabase; the app keeps the PKCE verifier and exchanges the
 * code itself (mobile/src/auth/oauth.ts). Nothing is read or stored here.
 *
 * Not an open redirect:
 * - the destination is fixed (this project's Supabase /authorize);
 * - the return address is fixed (the app's scheme, which Supabase also
 *   allowlists);
 * - the two values the app sends are shape-checked.
 * Older app versions still open Supabase directly, which keeps working.
 */
export const dynamic = "force-dynamic";

const PROVIDERS = new Set(["google", "apple"]);
const APP_REDIRECT = "rayhan://auth-callback";
// S256 of the verifier, base64url without padding: always 43 characters.
const CHALLENGE = /^[A-Za-z0-9_-]{43}$/;

const NO_STORE = { "Cache-Control": "no-store" };

function startFailed(): NextResponse {
  const html =
    '<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">' +
    '<meta name="viewport" content="width=device-width,initial-scale=1">' +
    "<title>ريحان</title></head>" +
    '<body style="font-family:system-ui,sans-serif;padding:24px;line-height:1.8">' +
    "تعذّر بدء تسجيل الدخول. أغلق هذه النافذة وحاول مرة أخرى من التطبيق." +
    "</body></html>";
  return new NextResponse(html, {
    status: 400,
    headers: { "Content-Type": "text/html; charset=utf-8", ...NO_STORE },
  });
}

export function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const provider = params.get("provider") ?? "";
  const challenge = params.get("code_challenge") ?? "";
  const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;

  if (!supabaseUrl || !PROVIDERS.has(provider) || !CHALLENGE.test(challenge)) {
    return startFailed();
  }

  const target = new URL("/auth/v1/authorize", supabaseUrl);
  target.searchParams.set("provider", provider);
  target.searchParams.set("redirect_to", APP_REDIRECT);
  target.searchParams.set("code_challenge", challenge);
  target.searchParams.set("code_challenge_method", "s256");

  const res = NextResponse.redirect(target.toString(), 302);
  res.headers.set("Cache-Control", "no-store");
  return res;
}
