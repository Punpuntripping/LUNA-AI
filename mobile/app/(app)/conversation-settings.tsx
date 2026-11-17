import { AppText } from "@/components/AppText";
import { Screen } from "@/components/Screen";
import { DetailLevelControl } from "@/components/settings/DetailLevelControl";
import { PushNotificationsSection } from "@/components/settings/PushNotificationsSection";

// «إعدادات المحادثة» — the web's ConversationSettingsDialog: مستوى التفصيل + الإشعارات.
export default function ConversationSettingsScreen() {
  return (
    <Screen>
      <AppText variant="sm" tone="muted">
        خيارات تتحكم في طريقة إجابة ريحان في جميع محادثاتك.
      </AppText>
      <AppText variant="base" weight={600}>
        مستوى التفصيل
      </AppText>
      <DetailLevelControl />
      <PushNotificationsSection />
    </Screen>
  );
}
