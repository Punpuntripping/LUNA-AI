import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { ActivityIndicator, StyleSheet, View } from "react-native";

import { getUsage, type UsageBar } from "@/api/usage";
import { usageKeys } from "@/chat/use-parallel-cap";
import { AppText } from "@/components/AppText";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Screen } from "@/components/Screen";
import { formatNumber } from "@/lib/format";
import { useTheme } from "@/theme/ThemeProvider";

// «حدود الاستخدام» — port of the web's UsageLimitsDialog: the plan, the points
// windows (session / weekly / monthly), OCR pages and the library allowance.
// Same copy and the same rules as the web; read fresh on every visit.

const MIN_MS = 60_000;
const HOUR_MS = 60 * MIN_MS;
const DAY_MS = 24 * HOUR_MS;

function formatReset(resetsAt: string | null | undefined, now: number): string {
  if (!resetsAt) return "";
  const target = Date.parse(resetsAt);
  if (Number.isNaN(target)) return "";
  const delta = target - now;
  if (delta <= 0) return "خلال لحظات";
  if (delta >= DAY_MS) {
    const days = Math.floor(delta / DAY_MS);
    return days === 1 ? "خلال يوم" : `خلال ${days} يوم`;
  }
  const hours = Math.floor(delta / HOUR_MS);
  const minutes = Math.floor((delta % HOUR_MS) / MIN_MS);
  if (hours >= 1) return minutes > 0 ? `خلال ${hours} ساعة و${minutes} دقيقة` : `خلال ${hours} ساعة`;
  if (minutes >= 1) return `خلال ${minutes} دقيقة`;
  return "خلال أقل من دقيقة";
}

/** Points may be fractional (1$ = 100 pts) — one decimal, trimmed. */
function formatAmount(value: number, fractionDigits: number): string {
  return formatNumber(fractionDigits > 0 ? Number(value.toFixed(fractionDigits)) : Math.round(value));
}

interface BarRowProps {
  label: string;
  unit: string;
  bar: UsageBar | null | undefined;
  now: number;
  fractionDigits?: number;
  /** A fixed-period meter (the library): its reset shows even at zero usage. */
  fixedWindow?: boolean;
}

function BarRow({ label, unit, bar, now, fractionDigits = 0, fixedWindow = false }: BarRowProps) {
  const { colours } = useTheme();
  if (!bar) return null;

  if (bar.limit === 0 || bar.limit === null) {
    return (
      <View style={styles.barHead}>
        <AppText variant="sm" weight={600}>
          {label}
        </AppText>
        <AppText variant="xs" tone="muted">
          {bar.limit === 0 ? "غير متاحة في باقتك الحالية" : `${formatAmount(bar.used, fractionDigits)} ${unit} — بلا حد`}
        </AppText>
      </View>
    );
  }

  const reset = formatReset(bar.resets_at, now);
  const fullyAvailable = bar.used <= 0 && !(fixedWindow && reset);
  const fill = bar.pct >= 100 ? colours.destructive : bar.pct >= 80 ? colours.warningFg : colours.primary;

  return (
    <View style={styles.bar}>
      <View style={styles.barHead}>
        <View style={styles.barLabel}>
          <AppText variant="sm" weight={600}>
            {label}
          </AppText>
          {fullyAvailable ? (
            <AppText variant="xs" tone="muted">
              متاحة بالكامل
            </AppText>
          ) : reset ? (
            <AppText variant="xs" tone="muted">{`يُعاد الاحتساب ${reset}`}</AppText>
          ) : null}
        </View>
        <AppText variant="xs" tone="muted">
          {`${formatNumber(bar.pct)}% — ${formatAmount(bar.used, fractionDigits)} / ${formatAmount(bar.limit, 0)} ${unit}`}
        </AppText>
      </View>
      <View style={[styles.track, { backgroundColor: colours.surface3 }]}>
        <View style={[styles.fill, { backgroundColor: fill, width: `${Math.max(2, Math.min(100, bar.pct))}%` }]} />
      </View>
    </View>
  );
}

export default function UsageScreen() {
  const { colours, radius } = useTheme();
  const { data, isPending, isError } = useQuery({
    queryKey: usageKeys.current(),
    queryFn: getUsage,
    staleTime: 0,
    refetchOnMount: "always",
  });
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), MIN_MS);
    return () => clearInterval(id);
  }, []);

  const plan = data?.plan ?? null;
  const expiry = plan?.expires_at && !plan.expired ? formatReset(plan.expires_at, now) : "";
  const card = { backgroundColor: colours.surface2, borderRadius: radius.xl };

  return (
    <Screen>
      <AppText variant="sm" tone="muted">
        باقتك الحالية واستهلاك النقاط حسب الجلسة والأسبوع والشهر.
      </AppText>

      {isPending ? (
        <ActivityIndicator color={colours.primary} />
      ) : isError || !data ? (
        <ErrorBanner message="تعذّر تحميل بيانات الاستخدام. حاول لاحقًا." />
      ) : data.locked ? (
        <View style={[styles.card, { backgroundColor: colours.warningBg, borderRadius: radius.xl }]} testID="usage-locked">
          <AppText variant="sm" weight={600} style={{ color: colours.warningFg }}>
            حسابك غير مفعّل بعد
          </AppText>
          <AppText variant="xs" style={{ color: colours.warningFg }}>
            تواصل معنا لتفعيل اشتراكك والبدء في استخدام ريحان.
          </AppText>
        </View>
      ) : (
        <>
          {plan ? (
            <View style={[styles.card, card]} testID="usage-plan">
              <AppText variant="base" weight={600}>{`الباقة: ${plan.name_ar ?? plan.plan_id}`}</AppText>
              {expiry ? <AppText variant="xs" tone="muted">{`ينتهي الاشتراك ${expiry}`}</AppText> : null}
              {plan.expired ? (
                <AppText variant="xs" tone="destructive">
                  انتهى اشتراكك — تُطبَّق حدود الباقة المجانية حتى التجديد.
                </AppText>
              ) : null}
            </View>
          ) : null}

          <View style={styles.section}>
            <AppText variant="base" weight={600}>
              نقاط الاستخدام
            </AppText>
            <BarRow label="الجلسة (5 ساعات)" unit="نقطة" bar={data.points?.session} now={now} fractionDigits={1} />
            <BarRow label="الأسبوعي (7 أيام)" unit="نقطة" bar={data.points?.weekly} now={now} fractionDigits={1} />
            <BarRow label="الشهري (30 يوماً)" unit="نقطة" bar={data.points?.monthly} now={now} fractionDigits={1} />
          </View>

          <View style={styles.section}>
            <AppText variant="base" weight={600}>
              استخراج النص (شهري)
            </AppText>
            <BarRow label="آخر 30 يوماً" unit="صفحة" bar={data.ocr?.monthly} now={now} />
          </View>

          {data.library ? (
            <View style={styles.section}>
              <AppText variant="base" weight={600}>
                فتح المصادر (المكتبة)
              </AppText>
              <BarRow label="هذه الفترة" unit="مصدر" bar={data.library.period} now={now} fixedWindow />
              <AppText variant="xs" tone="muted">
                يُحتسب فتح كل مصدر من المكتبة مرة واحدة فقط — العودة إليه لاحقاً مجانية.
              </AppText>
            </View>
          ) : null}

          <View style={[styles.card, card]}>
            <AppText variant="xs" tone="muted">
              تبدأ الجلسة عند إرسال أول رسالة وتستمر 5 ساعات ثم تتجدّد تلقائيًا. ويُحتسب الحد الأسبوعي على استهلاكك خلال
              آخر 7 أيام.
            </AppText>
          </View>
        </>
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  section: { gap: 10 },
  card: { padding: 14, gap: 4 },
  bar: { gap: 6 },
  barHead: { flexDirection: "row", alignItems: "flex-end", justifyContent: "space-between", gap: 8 },
  barLabel: { flexShrink: 1, gap: 2 },
  track: { height: 8, borderRadius: 4, overflow: "hidden" },
  fill: { height: 8, borderRadius: 4 },
});
