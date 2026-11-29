import { FlashList } from "@shopify/flash-list";
import { router } from "expo-router";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ActivityIndicator, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import {
  officialUrl as officialUrlFor,
  referenceDefiniteType,
  referenceLabel,
  referenceLibraryExitLabel,
  sourceViewExternalUrl,
  type Reference,
  type ReferenceSourceResponse,
} from "@contracts";

import { refreshAccessToken } from "@/auth/refresh";
import { ReferenceCard } from "@/components/artifact/ReferenceCard";
import { useReferences } from "@/components/artifact/use-artifact";
import { AppText } from "@/components/AppText";
import { openPaidFeaturePaywall, syncPaidFeatures } from "@/components/paywall/use-paid-features";
import { useIapEntryVisible } from "@/purchases/entry";
import { PAID_PLANS_CTA, showsPaidLockedReferences } from "@/purchases/paid-features";
import { useTheme } from "@/theme/ThemeProvider";

import {
  balanceCopy,
  failureCopy,
  isPaidPlanRefusal,
  paidSourcesAction,
  paidSourcesCopy,
  readerCopy,
  sourceUnavailableCopy,
  unlockedNotice,
  type FailureAction,
} from "./copy";
import { CrossRefs } from "./CrossRefs";
import { isHttpUrl, libraryWebUrl, openInBrowser } from "./exits";
import { RefusalCard } from "./RefusalCard";
import { SourceExits } from "./SourceExits";
import { SourceRowView } from "./SourceRowView";
import { extractSourceContent, sourceRows, type SourceRow } from "./source-rows";
import { useReferenceSource } from "./use-reference-source";

/**
 * How the reader leaves itself when it is shown in SourceSheet (a report's
 * `[n]`): the sheet closes, its Modal settles, then the reader goes on.
 */
export interface SourceReaderSheetHost {
  /** The refusal card's «حسناً» (the page's back): close the sheet. */
  back: () => void;
  /** Leave for the plans or the in-app browser: close the sheet, wait for
   *  its Modal to settle, then run `go`. */
  leave: (go: () => void) => void;
  /** The list's content height — the sheet sizes itself on it (ScrollSheet). */
  onContentSizeChange: (width: number, height: number) => void;
}

export interface SourceReaderProps {
  itemId: string;
  n: number;
  /** Shown in SourceSheet; absent = the `/source` page. */
  sheet?: SourceReaderSheetHost;
}

/** The `/source` page's navigation: back = the stack's back, links go at once. */
const PAGE_NAV: Pick<SourceReaderSheetHost, "back" | "leave"> = {
  back: () => router.back(),
  leave: (go) => go(),
};

/**
 * The native source reader (plan 05 §R2–R4). The reference card renders at
 * once from the FREE list (normally already cached by the artifact sheet);
 * the METERED reveal fires once, on open, only when the list says a source
 * exists. Long bodies are block-chunked into a virtualised list.
 *
 * Paid-only sources (owner 2026-11-25): when the list was withheld for this
 * plan (`paid_locked_count`) a tapped `[n]` lands here with no card — the
 * reveal is not even asked (the server would 403); the paid-sources card
 * shows instead, with «عرض الباقات» while the app sells.
 *
 * One component for both containers: the `/source/{itemId}/{n}` page (the
 * chat's `[n]`, deep links, push) and SourceSheet over a report (`sheet`).
 * In the sheet every exit — «عرض الباقات», the browser links of the card,
 * the source and its provenance — closes the sheet first and «حسناً» just
 * closes it; copy and share stay in place.
 */
export function SourceReader({ itemId, n, sheet }: SourceReaderProps) {
  const { colours } = useTheme();
  const insets = useSafeAreaInsets();
  const plansVisible = useIapEntryVisible();
  const nav = sheet ?? PAGE_NAV;
  const { leave } = nav;
  // A browser exit leaves the sheet; a non-http href (never opened) keeps it.
  const openLink = useCallback(
    (url: string) => {
      if (isHttpUrl(url)) leave(() => openInBrowser(url));
    },
    [leave],
  );
  const refs = useReferences(itemId);
  const reference = refs.data?.references.find((r) => r.n === n) ?? null;
  const paidLocked = showsPaidLockedReferences(refs.data);

  // Wait for the free list (no charge for a stub card). A list that failed, or
  // a number it does not know, still asks — the backend has the last word.
  const listSettled = !refs.isPending;
  const knownNoSource = reference !== null && !reference.has_source;
  const source = useReferenceSource(itemId, n, listSettled && !knownNoSource && !paidLocked);
  const [relogging, setRelogging] = useState(false);

  const result = source.data;
  const ok = result?.ok ? result.data : null;

  // A 403 from the reveal = `/auth/me` still said paid (the plan ended): re-read
  // it so the list's cache key — and the locks — follow.
  const refusedPaid = isPaidPlanRefusal(result);
  useEffect(() => {
    if (refusedPaid) syncPaidFeatures();
  }, [refusedPaid]);

  const rows = useMemo<SourceRow[]>(() => {
    if (!ok) return [];
    const libraryUrl = libraryWebUrl(ok.library_url ?? reference?.library_url);
    const external = reference ? officialUrlFor(reference, ok.source_view) : sourceViewExternalUrl(ok.source_view);
    return sourceRows(ok.source_view, {
      hasFullTextExit: !!(libraryUrl || external),
      definiteType: reference ? referenceDefiniteType(reference) : "النظام",
    });
  }, [ok, reference]);

  const login = async () => {
    setRelogging(true);
    try {
      // A dead refresh token signs the user out (the session store routes to
      // login) — the user asked for it with this button; nothing ejects them
      // on its own.
      await refreshAccessToken();
      await source.refetch();
    } catch {
      // Network failure: stay here; the card is still on screen.
    } finally {
      setRelogging(false);
    }
  };

  const header = (
    <View style={styles.header}>
      {reference ? (
        <ReferenceCard reference={reference} snippetLines={4} onOpenLink={openLink} />
      ) : refs.isPending || paidLocked ? null : (
        <AppText variant="sm" tone="muted">
          {readerCopy.missingReference}
        </AppText>
      )}
      <ReaderState
        reference={reference}
        loading={refs.isPending || source.isFetching}
        knownNoSource={knownNoSource}
        paidLocked={paidLocked}
        plansVisible={plansVisible}
        result={result}
        ok={ok}
        onRetry={() => void source.refetch()}
        onLogin={() => void login()}
        relogging={relogging}
        loaderColour={colours.primary}
        nav={nav}
      />
    </View>
  );

  return (
    <FlashList
      data={rows}
      keyExtractor={(row) => row.key}
      getItemType={(row) => row.kind}
      renderItem={({ item }) => <SourceRowView row={item} onOpenLink={openLink} />}
      ListHeaderComponent={header}
      ListFooterComponent={
        <ReaderFooter reference={reference} ok={ok} showCrossRefs={!!result || knownNoSource} onOpenLink={openLink} />
      }
      onContentSizeChange={sheet?.onContentSizeChange}
      // The sheet pads the sides (8 + 8) and the safe area itself, under «تراجع».
      contentContainerStyle={
        sheet ? styles.sheetContent : { paddingHorizontal: 16, paddingTop: 12, paddingBottom: 32 + insets.bottom }
      }
    />
  );
}

function actionLabel(action: FailureAction): string {
  switch (action) {
    case "retry":
      return readerCopy.retry;
    case "login":
      return readerCopy.login;
    case "plans":
      return PAID_PLANS_CTA;
    case "dismiss":
      return readerCopy.dismiss;
  }
}

function ReaderState({
  reference,
  loading,
  knownNoSource,
  paidLocked,
  plansVisible,
  result,
  ok,
  onRetry,
  onLogin,
  relogging,
  loaderColour,
  nav,
}: {
  reference: Reference | null;
  loading: boolean;
  knownNoSource: boolean;
  /** The list was withheld for this plan (`paid_locked_count`). */
  paidLocked: boolean;
  /** Purchase entry points are visible (the app sells). */
  plansVisible: boolean;
  result: ReturnType<typeof useReferenceSource>["data"];
  ok: ReferenceSourceResponse | null;
  onRetry: () => void;
  onLogin: () => void;
  relogging: boolean;
  loaderColour: string;
  nav: Pick<SourceReaderSheetHost, "back" | "leave">;
}) {
  const run = (action: FailureAction) => {
    if (action === "retry") onRetry();
    else if (action === "login") onLogin();
    else if (action === "plans") nav.leave(() => openPaidFeaturePaywall("sources"));
    else nav.back();
  };

  if (paidLocked && !ok) {
    const action = paidSourcesAction(plansVisible);
    return <RefusalCard copy={paidSourcesCopy} actionLabel={actionLabel(action)} onAction={() => run(action)} />;
  }
  if (knownNoSource) return <RefusalCard copy={sourceUnavailableCopy} />;
  if (loading && !relogging) {
    return (
      <View style={styles.loading} accessibilityLiveRegion="polite">
        <ActivityIndicator color={loaderColour} />
        <AppText variant="sm" tone="muted">
          {readerCopy.loading}
        </AppText>
      </View>
    );
  }
  if (ok) {
    return (
      <AppText variant="h3" weight={700} accessibilityRole="header" selectable>
        {ok.source_view.title || (reference ? referenceLabel(reference) : "المصدر")}
      </AppText>
    );
  }
  if (!result || result.ok) return null;

  const { copy, action } = failureCopy(result, { plansVisible });
  return <RefusalCard copy={copy} actionLabel={actionLabel(action)} onAction={() => run(action)} actionLoading={relogging} />;
}

function ReaderFooter({
  reference,
  ok,
  showCrossRefs,
  onOpenLink,
}: {
  reference: Reference | null;
  ok: ReferenceSourceResponse | null;
  showCrossRefs: boolean;
  onOpenLink: (url: string) => void;
}) {
  const { colours, radius } = useTheme();
  const crossRefs = showCrossRefs ? (reference?.cross_refs ?? []) : [];
  if (!ok) return <CrossRefs crossRefs={crossRefs} />;

  const view = ok.source_view;
  const notice = unlockedNotice(ok.unlocked);
  const charged = ok.unlocked.reason === "granted";
  const balance = ok.balance;
  const remaining = balance && balance.limit !== null ? Math.max(balance.limit - balance.used, 0) : null;
  // The reveal's answer wins; the card's is the fallback (compliance guides).
  const libraryUrl = libraryWebUrl(ok.library_url ?? reference?.library_url);
  const official = reference ? officialUrlFor(reference, view) : sourceViewExternalUrl(view);
  const title = view.title || (reference ? referenceLabel(reference) : "");

  return (
    <View style={styles.footer}>
      <CrossRefs crossRefs={crossRefs} />
      {notice ? (
        <View
          accessibilityRole="text"
          style={[
            styles.notice,
            { borderRadius: radius.default, backgroundColor: charged ? colours.accentSoft : colours.surface2 },
          ]}
        >
          <AppText variant="xs" tone={charged ? "primary" : "muted"}>
            {notice}
          </AppText>
          {balance && balance.limit !== null && remaining !== null ? (
            <View style={[styles.chip, { backgroundColor: colours.pillBg }]}>
              <AppText variant="xs" weight={600} style={{ color: colours.pillFg }}>
                {remaining > 0 ? balanceCopy.remaining(remaining, balance.limit) : balanceCopy.exhausted}
              </AppText>
            </View>
          ) : null}
        </View>
      ) : null}
      <SourceExits
        officialUrl={official}
        libraryUrl={libraryUrl}
        libraryLabel={reference ? referenceLibraryExitLabel(reference) : "فتح المصدر في ريحان"}
        content={extractSourceContent(view)}
        title={title}
        onOpenLink={onOpenLink}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  sheetContent: { paddingHorizontal: 8, paddingTop: 4, paddingBottom: 12 },
  header: { gap: 12, marginBottom: 12 },
  loading: { flexDirection: "row", alignItems: "center", gap: 8, paddingVertical: 12 },
  footer: { gap: 12 },
  notice: { padding: 10, gap: 6, flexDirection: "row", flexWrap: "wrap", alignItems: "center", marginTop: 12 },
  chip: { borderRadius: 999, paddingHorizontal: 8, paddingVertical: 2 },
});
