import { useState } from "react";
import { FlatList, StyleSheet, View } from "react-native";

import {
  filterLibraryFiles,
  LIBRARY_SEARCH_FROM,
  libraryFileLabel,
  libraryFilePick,
  libraryFileTypeLabel,
  type LibraryFilePick,
} from "@/attachments/library";
import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { ListRow, ListStatus, SheetHeading, SheetInput, sheetStyles } from "@/components/composer-extras/parts";
import { useLibraryFiles } from "@/files/use-files";

export interface LibraryFileSheetProps {
  visible: boolean;
  onClose: () => void;
  /** The chosen file — the caller dedups, caps and attaches it. */
  onPick: (pick: LibraryFilePick) => void;
}

/**
 * «من الملفات» — the web composer «+» → «مرفق» → «من الملفات» list
 * (ComposerPlusMenu MyFilesMenuList): the user's library newest first, as the
 * server returns it, one row per file (title, else file name, else «ملف») with
 * its type word; a search box narrows long libraries (above 6 files). Mounts —
 * and therefore fetches — only while open. One tap attaches one file.
 */
export function LibraryFileSheet({ visible, onClose, onPick }: LibraryFileSheetProps) {
  return (
    <Sheet visible={visible} onClose={onClose} testID="library-file-sheet">
      {visible ? <LibraryContent onClose={onClose} onPick={onPick} /> : null}
    </Sheet>
  );
}

function LibraryContent({ onClose, onPick }: Omit<LibraryFileSheetProps, "visible">) {
  const { data, isPending, isError } = useLibraryFiles();
  const [query, setQuery] = useState("");

  const files = data?.files ?? [];
  const shown = filterLibraryFiles(files, query);

  let status: { text: string; loading?: boolean } | null = null;
  if (isPending) status = { text: "جارٍ التحميل...", loading: true };
  else if (isError) status = { text: "تعذّر تحميل الملفات" };
  else if (files.length === 0) status = { text: "لا توجد ملفات بعد" };

  return (
    <View style={sheetStyles.body}>
      <SheetHeading icon="files" title="من الملفات" />
      {!status && files.length >= LIBRARY_SEARCH_FROM ? (
        <SheetInput
          value={query}
          onChangeText={setQuery}
          placeholder="ابحث في ملفاتك"
          accessibilityLabel="ابحث في ملفاتك"
          returnKeyType="search"
          autoCorrect={false}
          testID="library-file-search"
        />
      ) : null}
      {status ? (
        <ListStatus text={status.text} loading={status.loading} />
      ) : shown.length === 0 ? (
        <ListStatus text="لا نتائج" />
      ) : (
        <FlatList
          style={sheetStyles.list}
          data={shown}
          keyExtractor={(f) => f.file_id ?? f.item_id}
          keyboardShouldPersistTaps="handled"
          renderItem={({ item }) => {
            const type = libraryFileTypeLabel(item);
            return (
              <ListRow
                icon="document"
                label={libraryFileLabel(item)}
                trailing={
                  type ? (
                    <AppText variant="xs" tone="muted" style={styles.type}>
                      {type}
                    </AppText>
                  ) : undefined
                }
                onPress={() => {
                  onClose();
                  onPick(libraryFilePick(item));
                }}
                testID={`library-file-${item.file_id ?? item.item_id}`}
              />
            );
          }}
        />
      )}
      <View style={sheetStyles.buttons}>
        <Button label="إلغاء" variant="ghost" onPress={onClose} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  type: { flexShrink: 0 },
});
