import { router } from "expo-router";
import { ActivityIndicator, Pressable, StyleSheet, TextInput, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import type { UserTemplate } from "@contracts";

import { AppText } from "@/components/AppText";
import { DraftEditor } from "@/components/artifact/DraftEditor";
import { WorkspaceItemActionBar } from "@/components/artifact/WorkspaceItemActionBar";
import { Pill } from "@/components/collections/parts";
import { Icon } from "@/components/Icon";
import { openInBrowser } from "@/components/source/exits";
import { MarkdownScroll } from "@/components/workspace/MarkdownScroll";
import { formatDateTime } from "@/lib/format";
import { isWebCheckoutUrl } from "@/purchases/web-checkout-links";
import { TEMPLATES_COPY } from "@/templates/copy";
import { templateHref } from "@/templates/hrefs";
import {
  isTemplateTitleMissing,
  systemCopyRequest,
  templateEditorAccess,
  templateScopeLabel,
  templateSourceLinks,
} from "@/templates/templates-model";
import { useTemplateDraft } from "@/templates/use-template-draft";
import { useCreateTemplate, useTemplate } from "@/templates/use-templates";
import { fontFamilyFor } from "@/theme/fonts";
import { useTheme } from "@/theme/ThemeProvider";
import { typeVariants } from "@/theme/typography";

/**
 * `/templates/{id}` — one قالب (web app/templates/[id] → TemplateEditor): the
 * spinner, «حدث خطأ في تحميل القالب», or the editor. The stack header is the
 * layout's («قوالبي»).
 */
export function TemplateEditorScreen({ templateId }: { templateId: string }) {
  const { colours } = useTheme();
  const query = useTemplate(templateId);

  if (query.isPending) {
    return (
      <View style={[styles.centre, { backgroundColor: colours.canvas }]}>
        <ActivityIndicator color={colours.textMuted} />
      </View>
    );
  }
  if (query.isError || !query.data) {
    return (
      <View style={[styles.centre, { backgroundColor: colours.canvas }]} testID="template-load-error">
        <AppText variant="sm" tone="destructive" align="center">
          {TEMPLATES_COPY.loadOneError}
        </AppText>
      </View>
    );
  }
  // Keyed: one editor per قالب — never carry one's local edits to another.
  return <TemplateEditor key={query.data.template_id} template={query.data} />;
}

/**
 * The editor (web TemplateEditor over MarkdownDocEditor, laid out like the
 * app's note editor): the title (required — «العنوان مطلوب»), the autosave
 * line + «آخر تحديث», معاينة/تحرير, نسخ in the docked bar. A قالب عام is
 * read-only: title and body locked, no autosave line, and its bar offers the
 * sources and «انسخ إلى قوالبي».
 */
function TemplateEditor({ template }: { template: UserTemplate }) {
  const { colours } = useTheme();
  const insets = useSafeAreaInsets();
  const access = templateEditorAccess(template);
  const draft = useTemplateDraft(template, access.readOnly);
  const updated = template.updated_at ? formatDateTime(template.updated_at) : "";
  const titleMissing = isTemplateTitleMissing(draft.title);

  return (
    <View style={[styles.root, { backgroundColor: colours.canvas }]}>
      {access.showSystemBar ? <SystemTemplateBar template={template} /> : null}

      <View style={[styles.titleRow, { borderBottomColor: colours.border }]}>
        <TextInput
          testID="template-title"
          value={draft.title}
          onChangeText={draft.setTitle}
          editable={!access.readOnly}
          placeholder={TEMPLATES_COPY.titlePlaceholder}
          placeholderTextColor={titleMissing ? colours.destructive : colours.textSubtle}
          accessibilityLabel={TEMPLATES_COPY.createLabel}
          maxLength={500}
          returnKeyType="done"
          style={[
            styles.title,
            typeVariants.base,
            { fontFamily: fontFamilyFor[600], color: titleMissing ? colours.destructive : colours.textPrimary },
          ]}
        />
        {titleMissing ? (
          <AppText variant="xs" tone="destructive" accessibilityLiveRegion="polite" style={styles.titleError}>
            {TEMPLATES_COPY.titleRequired}
          </AppText>
        ) : null}
      </View>

      {access.showSaveStatus || updated ? (
        <View style={[styles.status, { borderBottomColor: colours.border }]}>
          <View style={styles.statusStart}>
            {access.showSaveStatus ? (
              <>
                {draft.saving ? <ActivityIndicator size="small" color={colours.textMuted} /> : null}
                <AppText variant="xs" tone="muted">
                  {draft.saving ? TEMPLATES_COPY.saving : draft.savedAt ? TEMPLATES_COPY.saved : TEMPLATES_COPY.autosaves}
                </AppText>
              </>
            ) : null}
          </View>
          {updated ? (
            <AppText variant="xs" tone="muted" style={styles.shrink}>
              {`${TEMPLATES_COPY.lastUpdated} ${updated}`}
            </AppText>
          ) : null}
        </View>
      ) : null}

      {draft.mode === "edit" ? (
        <DraftEditor
          value={draft.content}
          onChangeText={draft.setContent}
          readOnly={access.readOnly}
          bottomInset={insets.bottom}
          placeholder={TEMPLATES_COPY.bodyPlaceholder}
          label={TEMPLATES_COPY.bodyPlaceholder}
        />
      ) : (
        <MarkdownScroll content={draft.content} bottomInset={insets.bottom} testID="template-preview" />
      )}

      <WorkspaceItemActionBar
        copyText={draft.content}
        mode={draft.mode}
        onModeChange={draft.setMode}
        editDisabled={access.readOnly}
        bottomInset={insets.bottom}
      />
    </View>
  );
}

/** A قالب عام's bar (web SystemTemplateBar): the badge, «للقراءة فقط», its
 *  numbered sources, and «انسخ إلى قوالبي» → a private copy, opened at once. */
function SystemTemplateBar({ template }: { template: UserTemplate }) {
  const { colours, radius } = useTheme();
  const create = useCreateTemplate();
  const sources = templateSourceLinks(template.sources ?? []);

  const copyToMine = () => {
    create.mutate(systemCopyRequest(template), {
      onSuccess: (created) => router.push(templateHref(created.template_id)),
    });
  };

  return (
    <View style={[styles.systemBar, { borderBottomColor: colours.border, backgroundColor: colours.surface2 }]} testID="template-system-bar">
      <View style={styles.systemLine}>
        <Pill label={templateScopeLabel("system")} tone="outline" />
        <AppText variant="xs" tone="muted" style={styles.shrink}>
          {TEMPLATES_COPY.systemReadOnly}
        </AppText>
      </View>
      {sources.length > 0 ? (
        <View style={styles.systemLine}>
          <AppText variant="xs" tone="muted">
            {TEMPLATES_COPY.sources}
          </AppText>
          {sources.map((s) => (
            <Pressable
              key={`${s.n}-${s.url}`}
              accessibilityRole="link"
              accessibilityLabel={`المصدر ${s.n}`}
              hitSlop={8}
              onPress={() => {
                if (!isWebCheckoutUrl(s.url)) openInBrowser(s.url);
              }}
              style={styles.sourceLink}
            >
              <AppText variant="xs" style={{ color: colours.textSecondary, textDecorationLine: "underline" }}>
                {`[${s.n}]`}
              </AppText>
            </Pressable>
          ))}
        </View>
      ) : null}
      <View style={styles.systemLine}>
        {create.isError ? (
          <AppText variant="xs" tone="destructive" style={styles.shrink} accessibilityLiveRegion="polite">
            {TEMPLATES_COPY.copyError}
          </AppText>
        ) : null}
        <Pressable
          testID="template-copy-to-mine"
          accessibilityRole="button"
          accessibilityLabel={TEMPLATES_COPY.copyToMine}
          accessibilityState={{ disabled: create.isPending, busy: create.isPending }}
          disabled={create.isPending}
          onPress={copyToMine}
          style={({ pressed }) => [
            styles.copyButton,
            { borderColor: colours.border, borderRadius: radius.default, backgroundColor: pressed ? colours.surface3 : colours.surface1 },
          ]}
        >
          {create.isPending ? <ActivityIndicator size="small" color={colours.textMuted} /> : <Icon name="copy" size={14} colour={colours.textPrimary} />}
          <AppText variant="xs" weight={500}>
            {TEMPLATES_COPY.copyToMine}
          </AppText>
        </Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
  centre: { flex: 1, alignItems: "center", justifyContent: "center", padding: 32 },
  titleRow: { paddingHorizontal: 16, paddingVertical: 6, borderBottomWidth: StyleSheet.hairlineWidth },
  title: { minHeight: 44, textAlign: "right", writingDirection: "rtl", paddingVertical: 6 },
  titleError: { paddingBottom: 4 },
  status: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    flexWrap: "wrap",
    gap: 8,
    paddingHorizontal: 16,
    paddingVertical: 6,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  statusStart: { flexDirection: "row", alignItems: "center", gap: 6, flexShrink: 1 },
  shrink: { flexShrink: 1 },
  systemBar: { gap: 8, paddingHorizontal: 16, paddingVertical: 8, borderBottomWidth: StyleSheet.hairlineWidth },
  systemLine: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 8 },
  sourceLink: { minHeight: 32, justifyContent: "center" },
  copyButton: { flexDirection: "row", alignItems: "center", gap: 6, minHeight: 36, paddingHorizontal: 10, borderWidth: 1, marginStart: "auto" },
});
