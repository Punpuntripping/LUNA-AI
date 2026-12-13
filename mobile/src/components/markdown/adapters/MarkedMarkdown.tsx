import { useMemo } from "react";
import { StyleSheet, View } from "react-native";

import { splitStreamingContent } from "@contracts";

import { ReadingText } from "@/components/reading/ReadingText";
import { useIapEntryVisible } from "@/purchases/entry";
import { useTheme } from "@/theme/ThemeProvider";

import { openCheckoutPaywall } from "../open-external";
import type { MarkdownAdapterProps } from "../types";
import { Block } from "./marked/blocks";
import type { RenderCtx } from "./marked/context";
import { lexMarkdown } from "./marked/lex";

/** (B) `marked` lexer + our own RN renderer — pure JS, runs in any build. */
export function MarkedMarkdown({
  content,
  streaming = false,
  breaks = false,
  onCitationPress,
  isCitationPressable,
  citationLabel,
  renderFileRef,
  wiLinks,
  citationWiSeq,
  variant,
}: MarkdownAdapterProps) {
  const { colours } = useTheme();
  const onCheckoutPress = useIapEntryVisible() ? openCheckoutPaywall : undefined;
  const ctx = useMemo<RenderCtx>(
    () => ({
      colours,
      body: variant === "reader" ? "read" : "base",
      selectable: variant === "reader",
      onCitationPress,
      isCitationPressable,
      citationLabel,
      renderFileRef,
      onCheckoutPress,
      wiLinks,
      citationWiSeq,
    }),
    [
      colours,
      variant,
      onCitationPress,
      isCitationPressable,
      citationLabel,
      renderFileRef,
      onCheckoutPress,
      wiLinks,
      citationWiSeq,
    ],
  );

  // Streaming: settled prefix parsed once per boundary, tail re-parsed per flush (K4).
  const { prefix, tail } = streaming ? splitStreamingContent(content) : { prefix: content, tail: "" };
  const head = useMemo(() => lexMarkdown(prefix, breaks), [prefix, breaks]);
  const rest = useMemo(() => lexMarkdown(tail, breaks), [tail, breaks]);

  const blocks = (
    <View style={styles.root}>
      {head.map((t, i) => (
        <Block key={`p${i}`} token={t} ctx={ctx} />
      ))}
      {rest.map((t, i) => (
        <Block key={`t${i}`} token={t} ctx={ctx} />
      ))}
    </View>
  );
  // «إعدادات الخط» apply to what is READ — answers, outputs, sources. «رسائل
  // ريحان» bodies (the only `breaks` caller) are app messages and keep the
  // theme's size.
  return breaks ? blocks : <ReadingText>{blocks}</ReadingText>;
}

const styles = StyleSheet.create({
  root: { gap: 12, direction: "rtl" },
});
