import { memo } from "react";
import { StyleSheet, View } from "react-native";

import type { UserTemplate } from "@contracts";

import { AppText } from "@/components/AppText";
import { CardFrame, collectionStyles, Pill } from "@/components/collections/parts";
import { IconButton } from "@/components/IconButton";
import { formatRelativeTime } from "@/lib/format";
import { TEMPLATES_COPY } from "@/templates/copy";
import {
  templateCardBadges,
  templateCardTitle,
  templateContentPreview,
  templateDeleteCopy,
  templateScopeLabel,
} from "@/templates/templates-model";
import { useTheme } from "@/theme/ThemeProvider";

export interface TemplateCardProps {
  template: UserTemplate;
  onOpen: (t: UserTemplate) => void;
  onRequestDelete: (t: UserTemplate) => void;
}

/**
 * One قالب (web MyTemplatesGrid card): «قالب» + the scope + «من ريحان», the
 * title (2 lines), the markdown-stripped preview (3 lines), the relative time.
 * The corner trash is a sibling of the card, never inside its press target;
 * its label says delete (قالب خاص) or remove (قالب عام).
 */
export const TemplateCard = memo(function TemplateCard({ template, onOpen, onRequestDelete }: TemplateCardProps) {
  const { colours } = useTheme();
  const title = templateCardTitle(template.title);
  const preview = templateContentPreview(template.content_md ?? "");
  const updated = template.updated_at ? formatRelativeTime(template.updated_at) : "";
  const [scopeBadge, ...extraBadges] = templateCardBadges(template);

  return (
    <View style={collectionStyles.cardGap}>
      <CardFrame
        onPress={() => onOpen(template)}
        accessibilityLabel={`${title} — ${templateScopeLabel(template.scope)}`}
        testID={`template-card-${template.template_id}`}
      >
        <View style={styles.body}>
          <View style={collectionStyles.pills}>
            <Pill label={TEMPLATES_COPY.cardKind} tone="primary" />
            <Pill label={scopeBadge} tone="outline" />
            {extraBadges.map((b) => (
              <Pill key={b} label={b} tone="accent" />
            ))}
          </View>
          <AppText variant="sm" weight={700} numberOfLines={2}>
            {title}
          </AppText>
          {preview ? (
            <AppText variant="xs" tone="muted" numberOfLines={3} style={styles.preview}>
              {preview}
            </AppText>
          ) : null}
          {updated ? (
            <AppText variant="xs" style={[styles.date, { color: colours.textSubtle }]}>
              {updated}
            </AppText>
          ) : null}
        </View>
      </CardFrame>
      <View style={styles.corner}>
        <IconButton
          icon="trash"
          size={16}
          colour={colours.textMuted}
          label={templateDeleteCopy(template).a11y}
          onPress={() => onRequestDelete(template)}
          testID={`template-delete-${template.template_id}`}
        />
      </View>
    </View>
  );
});

const styles = StyleSheet.create({
  // Room at the end for the corner trash (web `pe-11`).
  body: { paddingEnd: 28 },
  preview: { marginTop: 6 },
  date: { marginTop: 12 },
  corner: { position: "absolute", top: 0, end: 0 },
});
