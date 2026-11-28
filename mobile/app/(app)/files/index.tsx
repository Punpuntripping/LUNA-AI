import { AppText } from "@/components/AppText";
import { Screen } from "@/components/Screen";
import { FILES_COPY } from "@/files/copy";

/** `/files` — «الملفات» (web app/files/page.tsx). PLACEHOLDER (plan 10 P0):
 *  WP-B replaces the body with the library + WP-C's «الخيوط» switch. */
export default function FilesRoute() {
  return (
    <Screen scroll={false} centred>
      <AppText variant="lg" weight={600} align="center">
        {FILES_COPY.pageTitle}
      </AppText>
    </Screen>
  );
}
