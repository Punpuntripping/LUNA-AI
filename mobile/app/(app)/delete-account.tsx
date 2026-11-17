import { useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet } from "react-native";

import { ApiError, errorMessage } from "@/api/errors";
import { useSession } from "@/auth/session-store";
import { AppText } from "@/components/AppText";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Screen } from "@/components/Screen";
import { TextField } from "@/components/TextField";
import { useTheme } from "@/theme/ThemeProvider";

// «حذف الحساب» — port of the web's DeleteAccountDialog. An account with a
// password confirms by entering it; one without types the phrase. The server
// owns that branch: a 422 on a password-less attempt flips to the password
// field. On success this device is signed out (the store), which takes the
// screen away; signing in again within 30 days offers the restore screen.

/** Type-to-confirm phrase for accounts with no password. */
const CONFIRM_PHRASE = "حذف حسابي";
const MSG_FALLBACK = "تعذّر حذف الحساب. حاول مجددًا.";

export default function DeleteAccountScreen() {
  const { colours, radius } = useTheme();
  const hasPassword = useSession((s) => s.user?.has_password ?? false);
  const deleteAccount = useSession((s) => s.deleteAccount);

  const [password, setPassword] = useState("");
  const [phrase, setPhrase] = useState("");
  const [passwordRequired, setPasswordRequired] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  const needsPassword = hasPassword || passwordRequired;
  const canConfirm = !deleting && (needsPassword ? password.length > 0 : phrase.trim() === CONFIRM_PHRASE);

  const confirm = async () => {
    if (!canConfirm) return;
    setError(null);
    setDeleting(true);
    try {
      await deleteAccount(needsPassword ? password : undefined);
    } catch (err) {
      if (err instanceof ApiError && err.kind === "http" && err.status === 401) {
        setError("كلمة المرور غير صحيحة");
      } else if (err instanceof ApiError && err.kind === "http" && err.status === 422) {
        setPasswordRequired(true);
        setError("أدخل كلمة المرور لتأكيد حذف الحساب");
      } else if (err instanceof ApiError && err.kind === "http" && err.status === 429) {
        setError("تم تجاوز الحد المسموح من المحاولات. حاول بعد قليل.");
      } else {
        setError(errorMessage(err, MSG_FALLBACK));
      }
      setDeleting(false);
    }
  };

  return (
    <Screen>
      <AppText variant="base" tone="secondary">
        سيتم إلغاء تنشيط حسابك فورًا وحذفه نهائيًا بعد 30 يومًا، بما في ذلك جميع القضايا والمحادثات والمستندات. يمكنك
        استعادة الحساب خلال هذه الفترة بتسجيل الدخول مجددًا.
      </AppText>

      {needsPassword ? (
        <TextField
          label="أدخل كلمة المرور للتأكيد"
          value={password}
          onChangeText={setPassword}
          secureTextEntry
          ltr
          autoCapitalize="none"
          autoCorrect={false}
          autoComplete="current-password"
          returnKeyType="done"
          onSubmitEditing={() => void confirm()}
          testID="delete-account-password"
        />
      ) : (
        <TextField
          label={`اكتب «${CONFIRM_PHRASE}» للتأكيد`}
          value={phrase}
          onChangeText={setPhrase}
          placeholder={CONFIRM_PHRASE}
          autoCorrect={false}
          returnKeyType="done"
          onSubmitEditing={() => void confirm()}
          testID="delete-account-confirm-phrase"
        />
      )}

      <ErrorBanner message={error} />

      <Pressable
        testID="delete-account-confirm"
        accessibilityRole="button"
        accessibilityLabel="حذف الحساب"
        accessibilityState={{ disabled: !canConfirm, busy: deleting }}
        disabled={!canConfirm}
        onPress={() => void confirm()}
        style={({ pressed }) => [
          styles.confirm,
          { backgroundColor: colours.destructive, borderRadius: radius.xl, opacity: !canConfirm ? 0.4 : pressed ? 0.7 : 1 },
        ]}
      >
        {deleting ? (
          <ActivityIndicator color={colours.primaryFg} />
        ) : (
          <AppText variant="base" weight={600} tone="onPrimary" align="center">
            حذف الحساب
          </AppText>
        )}
      </Pressable>
    </Screen>
  );
}

const styles = StyleSheet.create({
  confirm: { minHeight: 48, alignItems: "center", justifyContent: "center", paddingHorizontal: 16 },
});
