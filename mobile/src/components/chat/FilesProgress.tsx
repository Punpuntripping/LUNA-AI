import { memo } from "react";
import { StyleSheet, View } from "react-native";

import { FILES_NOTE_BODY, FILES_TITLE, filesCard } from "@/chat/files-progress";
import { useExtracting } from "@/chat/stream-store";

import { StageCard, StageNote, useNow } from "./StageCard";

/**
 * «تجهيز المستندات» — live card for the steps on the user's files (port of the
 * web's FilesProgress.tsx), shown in place of the typing indicator while
 * `ocr_progress` says a step is running; it gives way to the next indicator
 * (the deep search card, or the typing line) when they end. Only subscriber of
 * the stream's extracting slice; the timer ticks on local state.
 */
export const FilesProgress = memo(function FilesProgress({ conversationId }: { conversationId: string }) {
  const extracting = useExtracting(conversationId);
  const nowMs = useNow(extracting !== null);
  const card = filesCard(extracting, nowMs);

  return (
    <View style={styles.wrap} testID="files-progress">
      <StageNote running body={FILES_NOTE_BODY} />
      <StageCard
        title={FILES_TITLE}
        detail={card.detail}
        running
        elapsedMs={card.elapsedMs}
        liveLabel={card.liveLabel}
        cells={card.cells}
      />
    </View>
  );
});

const styles = StyleSheet.create({
  wrap: { gap: 8, alignSelf: "stretch" },
});
