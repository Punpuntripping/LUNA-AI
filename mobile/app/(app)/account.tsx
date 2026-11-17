import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { router, useFocusEffect, type Href } from "expo-router";
import { useCallback, useState } from "react";
import { Alert, StyleSheet, Switch, View } from "react-native";

import { getMarketingEmail, setMarketingEmail } from "@/api/auth";
import { errorMessage } from "@/api/errors";
import { useSession } from "@/auth/session-store";
import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Screen } from "@/components/Screen";
import { SettingsRow } from "@/components/settings/SettingsRow";
import { SUBSCRIPTION_PATH } from "@/components/subscription/subscription-model";
import { TextField } from "@/components/TextField";
import { useProfessionPrompt } from "@/profession/store";
import { useNotice } from "@/stores/notice";
import { useTheme } from "@/theme/ThemeProvider";

// «إعدادات الحساب» — port of the web's AccountSettingsDialog: the name Rayhan
// uses, the password, marketing email, sessions and account deletion (same
// copy, same endpoints). The web's subscription-cancel and stored-card
// sections are NOT here: billing lives on «الاشتراك» (store rules).

const marketingKey = ["preferences", "marketing-email"] as const;
/** Mirrors users.preferred_name VARCHAR(60); the server caps it again. */
const NAME_MAX = 60;

export default function AccountScreen() {
  const email = useSession((s) => s.user?.email ?? "");
  const hasPassword = useSession((s) => s.user?.has_password ?? false);
  const notice = useNotice((s) => s.notice);
  const clearNotice = useNotice((s) => s.clear);

  // A notice handed over by a sub-screen («تم تغيير كلمة المرور») shows until
  // this screen loses focus.
  useFocusEffect(useCallback(() => clearNotice, [clearNotice]));

  return (
    <Screen>
      <ErrorBanner message={notice} tone="info" />

      <PreferredNameSection />

      <View style={styles.section}>
        <AppText variant="sm" weight={600} tone="secondary">
          البريد الإلكتروني
        </AppText>
        <AppText variant="base" selectable>
          {email}
        </AppText>
        <MarketingEmailRow />
      </View>

      <View style={styles.rows}>
        <SettingsRow
          icon="edit"
          label={hasPassword ? "تغيير كلمة المرور" : "تعيين كلمة مرور"}
          onPress={() => router.push("/change-password")}
          testID="account-change-password"
        />
        {/* Reopens «وش أقرب وصف لك؟» with the stored answer pre-selected (ProfessionPromptHost). */}
        <SettingsRow
          icon="professionEntrepreneur"
          label="تغيير المهنة"
          onPress={() => useProfessionPrompt.getState().open()}
          testID="account-change-profession"
        />
        {/* The running plan and who bills it — shown with in-app purchases off too. */}
        <SettingsRow
          icon="sparkles"
          label="الاشتراك"
          onPress={() => router.push(SUBSCRIPTION_PATH as Href)}
          testID="account-subscription"
        />
      </View>

      <SessionsSection />

      <View style={styles.section}>
        <AppText variant="sm" weight={600} tone="destructive">
          منطقة الخطر
        </AppText>
        <AppText variant="sm" tone="muted">
          حذف الحساب نهائيًا بعد 30 يومًا، بما في ذلك جميع القضايا والمحادثات والمستندات.
        </AppText>
        <SettingsRow
          icon="trash"
          label="حذف الحساب"
          onPress={() => router.push("/delete-account" as Href)}
          testID="account-delete"
        />
      </View>
    </Screen>
  );
}

/** «بماذا تحب أن نناديك؟» — seeded from the resolved `call_name`; an emptied
 *  field clears the override (the server answers with the derived name). */
function PreferredNameSection() {
  const callName = useSession((s) => s.user?.call_name ?? "");
  const savePreferredName = useSession((s) => s.savePreferredName);
  const [seed, setSeed] = useState(callName);
  const [name, setName] = useState(callName);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The stored name changed (a save, or /auth/me): show what the server holds.
  if (callName !== seed) {
    setSeed(callName);
    setName(callName);
  }

  const save = async () => {
    setError(null);
    setSaved(false);
    setSaving(true);
    try {
      await savePreferredName(name.trim() || null);
      setSaved(true);
    } catch (err) {
      setError(errorMessage(err, "تعذّر حفظ الاسم. حاول مجددًا."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <View style={styles.section}>
      <TextField
        label="بماذا تحب أن نناديك؟"
        value={name}
        onChangeText={(text) => {
          setName(text);
          setSaved(false);
        }}
        maxLength={NAME_MAX}
        placeholder="مثال: أبو محمد"
        autoCorrect={false}
        error={error}
        testID="preferred-name-input"
      />
      <AppText variant="xs" tone="muted">
        الاسم الذي يستخدمه ريحان عند مخاطبتك. الافتراضي هو اسمك عند التسجيل.
      </AppText>
      {saved ? (
        <AppText variant="sm" tone="link" testID="preferred-name-success">
          تم الحفظ.
        </AppText>
      ) : null}
      <Button
        label="حفظ"
        variant="secondary"
        loading={saving}
        disabled={name.trim() === callName}
        onPress={() => void save()}
        testID="preferred-name-submit"
      />
    </View>
  );
}

/** Marketing-email consent. Silent on a failed read, like the web: no state → no row. */
function MarketingEmailRow() {
  const { colours } = useTheme();
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: marketingKey, queryFn: getMarketingEmail });
  const update = useMutation({
    mutationFn: setMarketingEmail,
    onSuccess: (next) => qc.setQueryData(marketingKey, next),
  });
  if (!data) return null;
  return (
    <View style={styles.marketing}>
      <View style={styles.switchRow}>
        <AppText variant="sm" tone="muted" style={styles.switchLabel}>
          استلام محتوى ترويجي وتحديثات عبر البريد الإلكتروني. رسائل حسابك (كتأكيد التسجيل وانتهاء الاشتراك) تصلك في كل
          الأحوال.
        </AppText>
        <Switch
          value={data.marketing_opt_in}
          onValueChange={(v) => update.mutate(v)}
          disabled={update.isPending}
          trackColor={{ true: colours.primary, false: colours.borderStrong }}
          accessibilityLabel="استلام محتوى ترويجي عبر البريد الإلكتروني"
          testID="marketing-email-switch"
        />
      </View>
      {update.isError ? (
        <AppText variant="xs" tone="destructive">
          تعذّر حفظ التفضيل. حاول مرة أخرى.
        </AppText>
      ) : null}
    </View>
  );
}

/** «الجلسات» — end every session, this device included (native confirm first). */
function SessionsSection() {
  const logoutAll = useSession((s) => s.logoutAll);
  const [leaving, setLeaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    setError(null);
    setLeaving(true);
    try {
      await logoutAll();
    } catch {
      setError("تعذّر تسجيل الخروج من الأجهزة. حاول مجددًا.");
      setLeaving(false);
    }
  };

  return (
    <View style={styles.section}>
      <AppText variant="sm" weight={600} tone="secondary">
        الجلسات
      </AppText>
      <AppText variant="sm" tone="muted">
        إنهاء جميع الجلسات النشطة. قد تستغرق الأجهزة الأخرى حتى ساعة حتى تُغلق جلساتها بالكامل.
      </AppText>
      <Button
        label="تسجيل الخروج من جميع الأجهزة"
        variant="secondary"
        loading={leaving}
        onPress={() =>
          Alert.alert("تسجيل الخروج من جميع الأجهزة؟", "سيتم تسجيل خروجك من جميع الأجهزة بما فيها هذا الجهاز.", [
            { text: "إلغاء", style: "cancel" },
            { text: "تسجيل الخروج", style: "destructive", onPress: () => void run() },
          ])
        }
        testID="logout-all-button"
      />
      <ErrorBanner message={error} />
    </View>
  );
}

const styles = StyleSheet.create({
  section: { gap: 6 },
  rows: { gap: 8 },
  marketing: { gap: 4, marginTop: 6 },
  switchRow: { flexDirection: "row", alignItems: "center", gap: 12 },
  switchLabel: { flex: 1 },
});
