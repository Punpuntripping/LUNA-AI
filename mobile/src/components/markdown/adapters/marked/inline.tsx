import type { MarkedToken, Token } from "marked";
import { Fragment, type ReactNode } from "react";
import { Text } from "react-native";

import { splitWiAliases, wiLinkLabel } from "@/lib/markdown/wi-aliases";
import { fontFamilyFor } from "@/theme/fonts";

import { decodeEntities } from "../../entities";
import { linkTarget, LRI, PDI } from "../../links";
import { openExternal } from "../../open-external";
import { MONO, type RenderCtx } from "./context";

/** Inline tokens → nested <Text>. Nested Text inherits family/size/colour
 *  from the enclosing AppText, so only the delta is styled here; weight is
 *  always a family switch (Android ignores fontWeight on custom fonts). */
export function renderInline(tokens: Token[] | undefined, ctx: RenderCtx, keyPrefix = "i"): ReactNode[] {
  if (!tokens) return [];
  return tokens.map((raw, i) => {
    const token = raw as MarkedToken;
    const key = `${keyPrefix}${i}`;
    switch (token.type) {
      case "text":
        return token.tokens?.length ? (
          <Text key={key}>{renderInline(token.tokens, ctx, key)}</Text>
        ) : (
          renderPlainText(decodeEntities(token.text), ctx, key)
        );
      case "escape":
        return token.text;
      case "strong":
        return (
          <Text key={key} style={{ fontFamily: fontFamilyFor[700] }}>
            {renderInline(token.tokens, ctx, key)}
          </Text>
        );
      case "em":
        // Naskh has no italic face; an oblique Arabic glyph reads as broken.
        return (
          <Text key={key} style={{ color: ctx.colours.textSecondary }}>
            {renderInline(token.tokens, ctx, key)}
          </Text>
        );
      case "del":
        return (
          <Text key={key} style={{ textDecorationLine: "line-through" }}>
            {renderInline(token.tokens, ctx, key)}
          </Text>
        );
      case "codespan":
        return (
          <Text
            key={key}
            style={{ fontFamily: MONO, fontSize: 14, color: ctx.colours.textPrimary, backgroundColor: ctx.colours.surface2 }}
          >
            {`${LRI} ${token.text} ${PDI}`}
          </Text>
        );
      case "br":
        return "\n";
      case "link":
        return renderLink(token.href, token.tokens, ctx, key);
      case "html":
        return /^<br\s*\/?>$/i.test(token.text.trim()) ? "\n" : null;
      case "image":
        return null; // stripped upstream (K1 stripMarkdownImages); never rendered inline
      default:
        return null;
    }
  });
}

/** A leaf text run: as it is, or — with `ctx.wiLinks` (the report viewer) —
 *  cut at the «WI-3» aliases that have a card, each one a link that opens it
 *  (web MarkdownRenderer `abbr`, remark-wi-links). An alias with no card stays
 *  text: never a dead link. */
function renderPlainText(text: string, ctx: RenderCtx, key: string): ReactNode {
  const wiLinks = ctx.wiLinks;
  if (!wiLinks || !text.includes("WI")) return text;
  const segments = splitWiAliases(text, (seq) => wiLinks.resolve(seq));
  if (segments.length === 1 && !("itemId" in segments[0])) return text;
  return (
    <Fragment key={key}>
      {segments.map((segment, i) =>
        "itemId" in segment ? (
          <Text
            key={`${key}w${i}`}
            accessibilityRole="link"
            accessibilityLabel={wiLinkLabel(segment.seq)}
            onPress={() => wiLinks.open(segment.itemId)}
            style={{ color: ctx.colours.primary, textDecorationLine: "underline" }}
          >
            {/* An LTR island, so «WI-1» never reads «1-WI» between Arabic words. */}
            {`${LRI}${segment.text}${PDI}`}
          </Text>
        ) : (
          segment.text
        ),
      )}
    </Fragment>
  );
}

function renderLink(href: string, children: Token[], ctx: RenderCtx, key: string): ReactNode {
  const target = linkTarget(href);
  if (target.kind === "citation") return <CitationPill key={key} n={target.n} ctx={ctx} />;
  // A link's own text is never re-linked (web: remark-wi-links skips links).
  const inner = ctx.wiLinks ? { ...ctx, wiLinks: undefined } : ctx;
  // «من مستنداتك» (web MarkdownRenderer `data`): the host's chip — an inline
  // view inside the paragraph's Text — or nothing when it has no row for the ref.
  if (target.kind === "fileRef") {
    if (!ctx.renderFileRef) return <Text key={key}>{renderInline(children, inner, key)}</Text>;
    return <Fragment key={key}>{ctx.renderFileRef(target.ref)}</Fragment>;
  }
  // The web checkout never opens in the browser (P6, store rules): the paywall
  // when entry points are visible, else plain text like any dropped scheme (K3).
  const onPress =
    target.kind === "external" ? () => openExternal(target.url) : target.kind === "checkout" ? ctx.onCheckoutPress : undefined;
  if (!onPress) return <Text key={key}>{renderInline(children, inner, key)}</Text>;
  return (
    <Text
      key={key}
      accessibilityRole="link"
      onPress={onPress}
      style={{ color: ctx.colours.primary, textDecorationLine: "underline" }}
    >
      {renderInline(children, inner, key)}
    </Text>
  );
}

/** «[N]» marker (web CitationMarker / QuoteRefMarker): LTR-isolated, primary
 *  on a soft brand ground; muted and inert when the message has no search
 *  artifact, or when the host says this number opens nothing
 *  (`isCitationPressable`).
 *
 *  Accessibility: the role must stay "link" — RN Android turns a NESTED Text
 *  into a focusable, activatable span only for that role (TextLayoutManager
 *  `roleIsLink`) and already exposes the span with the Button class. RN reads
 *  such spans by their visible text on both platforms (Android
 *  ReactTextViewAccessibilityDelegate `AccessibilityLinks`, iOS
 *  RCTParagraphComponentAccessibilityProvider), so the label below only takes
 *  effect if the marker ever becomes its own view. */
function CitationPill({ n, ctx }: { n: number; ctx: RenderCtx }) {
  const onPress = ctx.onCitationPress && (ctx.isCitationPressable?.(n) ?? true) ? ctx.onCitationPress : undefined;
  // «البحث التكميلي» (D23, web WiCitationChip): a source carried from an
  // earlier report shows that report's «WI-seq» — the card chip look — and
  // still opens source n.
  const seq = ctx.citationWiSeq?.(n) ?? null;
  if (seq !== null) {
    return (
      <Text
        accessibilityRole={onPress ? "link" : undefined}
        accessibilityLabel={`فتح المرجع رقم ${n} — مصدر من WI-${seq}`}
        onPress={onPress ? () => onPress(n) : undefined}
        suppressHighlighting={false}
        style={{
          fontFamily: fontFamilyFor[500],
          fontSize: 12,
          color: ctx.colours.textSecondary,
          backgroundColor: ctx.colours.surface2,
          opacity: onPress ? 1 : 0.7,
        }}
      >
        {`${LRI} WI-${seq} ${PDI}`}
      </Text>
    );
  }
  return (
    <Text
      accessibilityRole={onPress ? "link" : undefined}
      accessibilityLabel={ctx.citationLabel?.(n) ?? `فتح المرجع رقم ${n}`}
      onPress={onPress ? () => onPress(n) : undefined}
      suppressHighlighting={false}
      style={{
        fontFamily: fontFamilyFor[600],
        fontSize: 13,
        color: ctx.colours.primary,
        backgroundColor: ctx.colours.brandSoftBg,
        opacity: onPress ? 1 : 0.7,
      }}
    >
      {`${LRI} [${n}] ${PDI}`}
    </Text>
  );
}
