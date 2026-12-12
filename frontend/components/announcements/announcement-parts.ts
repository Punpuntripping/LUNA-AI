import type { Announcement } from "@/lib/contracts";

// ─────────────────────────────────────────────────────────────────────────────
// «رسائل ريحان» — how the web lays a message out, read from the message itself.
// Pure (no React), so `node:test` can import it (__tests__/announcement-parts.test.ts).
//
// The message stays plain markdown: the app renders `body_md` as it is, so the
// owner writes links as ordinary markdown lines. The web only READS its shape,
// line by line:
//   lead    — everything before the first line that is nothing but a link
//   actions — that run of link-only lines (blank lines between them allowed),
//             then the row's own `link_label` + `link_url`, if set
//   note    — everything after the run (shown as the quiet footer line)
//   price   — the first lead line that is EXACTLY `**<price>** ~~<list>~~`
//             (e.g. `**1,690.90** ~~1,990.90~~`), shown as the big price under
//             the title. Still plain markdown, so the app shows it as bold +
//             struck text. Absent on every message without such a line.
// A body with no link-only line is all lead, so a message written before this
// layout (text + the single link button) renders as it always did.
// ─────────────────────────────────────────────────────────────────────────────

export interface AnnouncementAction {
  label: string;
  href: string;
}

/** The price headline: `now` large, `was` struck beside it. Latin digits, as written. */
export interface AnnouncementPriceHeadline {
  now: string;
  was: string;
}

export interface AnnouncementParts {
  lead: string;
  actions: AnnouncementAction[];
  note: string;
  /** Set only when the lead has a price line (see the header). */
  price?: AnnouncementPriceHeadline;
}

/**
 * An in-app path: one leading "/", never "//" or "/\" — browsers read both of
 * those as another host, and Next `Link` would follow them off-site. Anything
 * that is not an in-app path is treated as external (new tab).
 */
export function isInAppPath(href: string): boolean {
  return /^\/(?![/\\])/.test(href);
}

/** A whole line that is one markdown link. The target is checked separately. */
const ACTION_LINE = /^\s*\[([^\]\n]+)\]\(\s*([^\s)]+)\s*\)\s*$/;

/** Only an in-app path or an https URL becomes a tile; any other link line
 *  (`//host`, `/\host`, `http:`, `mailto:` …) stays as text in the prose. */
function isTileTarget(href: string): boolean {
  return isInAppPath(href) || href.startsWith("https://");
}

/** A Latin-digit amount: `690`, `690.90`, `1690.90` or `1,690.90`. */
const AMOUNT = String.raw`(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?`;

/** A whole line that is the price headline: `**<price>** ~~<list>~~`, nothing else. */
const PRICE_LINE = new RegExp(String.raw`^\s*\*\*(${AMOUNT})\*\*[ \t]+~~(${AMOUNT})~~\s*$`);

export function splitAnnouncementBody(
  item: Pick<Announcement, "body_md" | "link_label" | "link_url">,
): AnnouncementParts {
  const lead: string[] = [];
  const note: string[] = [];
  const actions: AnnouncementAction[] = [];
  let price: AnnouncementPriceHeadline | undefined;
  let phase: "lead" | "actions" | "note" = "lead";

  for (const line of item.body_md.split("\n")) {
    const match = phase === "note" ? null : ACTION_LINE.exec(line);
    if (match && isTileTarget(match[2])) {
      phase = "actions";
      actions.push({ label: match[1].trim(), href: match[2] });
      continue;
    }
    if (phase === "lead" && !price) {
      const priceMatch = PRICE_LINE.exec(line);
      if (priceMatch) {
        price = { now: priceMatch[1], was: priceMatch[2] };
        continue;
      }
    }
    if (phase === "actions") {
      if (line.trim() === "") continue;
      phase = "note";
    }
    (phase === "lead" ? lead : note).push(line);
  }

  if (item.link_label && item.link_url) {
    actions.push({ label: item.link_label, href: item.link_url });
  }
  return {
    lead: lead.join("\n").trim(),
    actions,
    note: note.join("\n").trim(),
    ...(price ? { price } : {}),
  };
}

/** A drawing that belongs to one subject (see `announcementArt`). */
export type AnnouncementArt = "comprehensive-search" | "yearly-offer";

/**
 * Page a message links to → the drawing it gets. Messages share one layout, so
 * a drawing must not land on a message that is not about it (the first
 * message, «طوّرنا ريحان: أسرع وأدق», is still unread for new paid users and
 * pops up). To give a future subject a drawing: add its page here and draw it
 * in `AnnouncementArt.tsx`. No DB column. (The yearly drawing is keyed on a
 * page + one query key, so it lives in `announcementArt` itself.)
 */
const ART_BY_PAGE: ReadonlyMap<string, AnnouncementArt> = new Map([
  ["/learn/comprehensive-search", "comprehensive-search"],
]);

/** A checkout page, `/pay/<plan>` (the plan itself does not matter). */
const PAY_PAGE = /^\/pay\/[^/]+$/;

/**
 * `?term=yearly` on a link target — the ONE query key the drawing reads. Any
 * other key (`offer=…`, utm) is ignored; a missing or different term = no.
 */
function linksYearlyTerm(target: string): boolean {
  const query = target.split("#")[0].split("?")[1];
  if (query === undefined) return false;
  try {
    return new URLSearchParams(query).get("term") === "yearly";
  } catch {
    return false;
  }
}

/**
 * The drawing for a message, or null (→ the generic small icon). Decided by
 * the pages its BODY links to — query and hash ignored, except that a link to
 * `/pay/<plan>` gets the yearly drawing only with `term=yearly` (12 months →
 * one year; it fits any yearly offer, not one campaign). The link button
 * (`link_url`) does not count.
 */
export function announcementArt(item: Pick<Announcement, "body_md">): AnnouncementArt | null {
  const bodyLink = /\]\(\s*([^\s)]+)/g; // every markdown link target: `](target`
  let match: RegExpExecArray | null;
  while ((match = bodyLink.exec(item.body_md)) !== null) {
    const page = match[1].split(/[?#]/)[0].replace(/(.)\/+$/, "$1");
    const art = ART_BY_PAGE.get(page);
    if (art) return art;
    if (PAY_PAGE.test(page) && linksYearlyTerm(match[1])) return "yearly-offer";
  }
  return null;
}
