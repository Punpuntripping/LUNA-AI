import { router, useFocusEffect, useLocalSearchParams } from "expo-router";
import { useCallback, useState } from "react";
import { StyleSheet, View } from "react-native";

import { requestOtp } from "@/api/auth";
import { errorMessage } from "@/api/errors";
import { isOtpUnavailable, MSG_OTP_PASSWORD_FALLBACK, otpRequestOutcome, passwordLoginHref } from "@/auth/login-routes";
import { useSession } from "@/auth/session-store";
import { AppText } from "@/components/AppText";
import { AuthHeader } from "@/components/AuthHeader";
import { Button } from "@/components/Button";
import { CODE_LENGTH, CodeInput } from "@/components/CodeInput";
import { ErrorBanner } from "@/components/ErrorBanner";
import { LinkText } from "@/components/LinkText";
import { Screen } from "@/components/Screen";
import { TextField } from "@/components/TextField";
import { useCooldown } from "@/hooks/use-cooldown";
import { validateEmail } from "@/lib/validation";

const RESEND_COOLDOWN_S = 60;
const LABEL_PASSWORD_LOGIN = "تسجيل الدخول باستخدام كلمة المرور";

// The signed-out landing: «تسجيل الدخول» by an emailed 6-digit code (POST
// /auth/otp/request → /auth/otp/verify). The password form is one tap away
// (/login-password) and takes over whenever codes cannot be sent.
export default function LoginScreen() {
  const params = useLocalSearchParams<{ email?: string }>();
  const loginWithOtp = useSession((s) => s.loginWithOtp);

  const [step, setStep] = useState<"email" | "code">("email");
  const [email, setEmail] = useState(params.email ?? "");
  const [emailError, setEmailError] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [serverError, setServerError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const cooldown = useCooldown(RESEND_COOLDOWN_S);

  // Back from the password form with a different email: take it and ask for
  // a code for THAT address (adjust-state-on-param-change, no effect).
  const [syncedEmailParam, setSyncedEmailParam] = useState(params.email);
  if (params.email !== syncedEmailParam) {
    setSyncedEmailParam(params.email);
    if (params.email && params.email !== email.trim()) {
      setEmail(params.email);
      setStep("email");
    }
  }

  // No stale error banner or half-typed code when the screen is left.
  useFocusEffect(
    useCallback(
      () => () => {
        setEmailError(null);
        setServerError(null);
        setCode("");
      },
      [],
    ),
  );

  const goToPassword = (notice?: string) => router.push(passwordLoginHref(email, notice));

  /** POST /auth/otp/request. True = a code may be on its way. */
  const request = async (): Promise<boolean> => {
    setServerError(null);
    setBusy(true);
    try {
      if (otpRequestOutcome(await requestOtp(email.trim())) === "fallback") {
        goToPassword(MSG_OTP_PASSWORD_FALLBACK);
        return false;
      }
      cooldown.start();
      return true;
    } catch (e) {
      if (isOtpUnavailable(e)) goToPassword(MSG_OTP_PASSWORD_FALLBACK);
      else setServerError(errorMessage(e));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const send = async () => {
    const err = validateEmail(email);
    setEmailError(err);
    setServerError(null);
    if (err) return;
    if (await request()) {
      setCode("");
      setStep("code");
    }
  };

  const resend = async () => {
    setCode("");
    await request();
  };

  const verify = async (value: string = code) => {
    if (value.length !== CODE_LENGTH || busy) return;
    setServerError(null);
    setBusy(true);
    try {
      await loginWithOtp(email.trim(), value);
      // The root guard swaps to (app) — nothing to navigate here.
    } catch (e) {
      // Switched off between the request and the verify: no code can work now.
      if (isOtpUnavailable(e)) goToPassword(MSG_OTP_PASSWORD_FALLBACK);
      else setServerError(errorMessage(e));
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  if (step === "email") {
    return (
      <Screen centred>
        <AuthHeader title="تسجيل الدخول" subtitle="أدخل بريدك الإلكتروني وسنرسل إليه رمز دخول صالحاً لمدة قصيرة" />
        <ErrorBanner message={serverError} />
        <TextField
          label="البريد الإلكتروني"
          value={email}
          onChangeText={setEmail}
          error={emailError}
          ltr
          autoCapitalize="none"
          autoCorrect={false}
          autoComplete="email"
          keyboardType="email-address"
          textContentType="emailAddress"
          returnKeyType="send"
          onSubmitEditing={send}
          testID="otp-email"
        />
        <Button label="إرسال الرمز" onPress={send} loading={busy} testID="otp-send" />
        <Button
          label={LABEL_PASSWORD_LOGIN}
          variant="secondary"
          onPress={() => goToPassword()}
          disabled={busy}
          testID="login-use-password"
        />
        <View style={styles.links}>
          <View style={styles.row}>
            <AppText variant="sm" tone="muted">
              ليس لديك حساب؟
            </AppText>
            <LinkText label="إنشاء حساب" onPress={() => router.push("/signup")} />
          </View>
        </View>
      </Screen>
    );
  }

  return (
    <Screen centred>
      {/* Non-committal like the web: the same 200 comes back for an address
          that will never get an email (unknown account). */}
      <AuthHeader title="أدخل الرمز" subtitle="إذا كان البريد مسجّلاً لدينا، أرسلنا إليه رمز الدخول" />
      <AppText variant="sm" weight={600} align="center">
        {email.trim()}
      </AppText>
      <ErrorBanner message={serverError} />
      <CodeInput value={code} onChange={setCode} onComplete={verify} error={!!serverError} editable={!busy} testID="otp-code" />
      <Button label="تأكيد" onPress={() => verify()} loading={busy} disabled={code.length !== CODE_LENGTH} testID="otp-verify" />
      <View style={styles.codeLinks}>
        {cooldown.active ? (
          <AppText variant="sm" tone="muted" align="center">
            {`إعادة الإرسال بعد ${cooldown.secondsLeft} ثانية`}
          </AppText>
        ) : (
          <LinkText label="إعادة إرسال الرمز" onPress={resend} disabled={busy} align="center" />
        )}
        <LinkText label="تغيير البريد الإلكتروني" onPress={() => setStep("email")} disabled={busy} align="center" />
        <LinkText
          label={LABEL_PASSWORD_LOGIN}
          onPress={() => goToPassword()}
          disabled={busy}
          align="center"
          testID="login-code-use-password"
        />
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  links: { alignItems: "center", marginTop: 4 },
  // Full-width rows, text centred: a shrink-to-fit link box clipped
  // «تسجيل الدخول باستخدام كلمة المرور» on Android (QA 2026-12-03).
  codeLinks: { alignItems: "stretch", marginTop: 4 },
  row: { flexDirection: "row", alignItems: "center", gap: 6 },
});
