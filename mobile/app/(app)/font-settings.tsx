import { AppText } from "@/components/AppText";
import { FontSettingsPanel } from "@/components/reading/FontSettingsPanel";
import { Screen } from "@/components/Screen";

// «إعدادات الخط» — size, line spacing and justification of what is read
// (answers, outputs, sources). Saved on this device.
export default function FontSettingsScreen() {
  return (
    <Screen>
      <AppText variant="sm" tone="muted">
        تنطبق على نص الإجابات والمخرجات والمصادر، وتُحفظ على هذا الجهاز.
      </AppText>
      <FontSettingsPanel preview />
    </Screen>
  );
}
