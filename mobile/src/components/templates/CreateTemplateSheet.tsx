import { router } from "expo-router";
import { useState } from "react";
import { StyleSheet, View } from "react-native";

import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { ErrorText, SheetHeading, SheetInput, sheetStyles } from "@/components/composer-extras/parts";
import { TEMPLATES_COPY } from "@/templates/copy";
import { templateHref } from "@/templates/hrefs";
import { validateNewTemplateTitle } from "@/templates/templates-model";
import { useCreateTemplate } from "@/templates/use-templates";

/**
 * «قالب جديد» (web CreateTemplateDialog): a title, then `POST /templates`
 * with an empty body and straight into the editor. Fresh form on every open
 * (the content mounts only while visible).
 */
export function CreateTemplateSheet({ visible, onClose }: { visible: boolean; onClose: () => void }) {
  return (
    <Sheet visible={visible} onClose={onClose} testID="template-create-sheet">
      {visible ? <CreateContent onClose={onClose} /> : null}
    </Sheet>
  );
}

function CreateContent({ onClose }: { onClose: () => void }) {
  const create = useCreateTemplate();
  const [title, setTitle] = useState("");
  const [error, setError] = useState<string | null>(null);

  const submit = () => {
    const v = validateNewTemplateTitle(title);
    if (!v.ok) {
      setError(v.error);
      return;
    }
    create.mutate(
      { title: v.title, content_md: "" },
      {
        onSuccess: (template) => {
          onClose();
          router.push(templateHref(template.template_id));
        },
        onError: () => setError(TEMPLATES_COPY.createError),
      },
    );
  };

  return (
    <View style={sheetStyles.body}>
      <SheetHeading icon="template" title={TEMPLATES_COPY.createTitle} />
      <AppText variant="sm" tone="muted">
        {TEMPLATES_COPY.createDescription}
      </AppText>
      {error ? <ErrorText text={error} /> : null}
      <AppText variant="sm" weight={500} style={styles.label}>
        {TEMPLATES_COPY.createLabel}
      </AppText>
      <SheetInput
        value={title}
        onChangeText={(v) => {
          setTitle(v);
          if (error) setError(null);
        }}
        autoFocus
        maxLength={500}
        placeholder={TEMPLATES_COPY.createPlaceholder}
        accessibilityLabel={TEMPLATES_COPY.createLabel}
        returnKeyType="done"
        onSubmitEditing={submit}
        testID="template-create-title"
      />
      <View style={sheetStyles.buttons}>
        <Button
          label={TEMPLATES_COPY.createConfirm}
          onPress={submit}
          disabled={!title.trim()}
          loading={create.isPending}
          testID="template-create-confirm"
        />
        <Button label={TEMPLATES_COPY.cancel} variant="ghost" onPress={onClose} disabled={create.isPending} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  label: { marginBottom: -4 },
});
