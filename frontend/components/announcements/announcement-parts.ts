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
// A body with no link-only line is all lead, so a message written before this
// layout (text + the single link button) renders as it always did.
// ─────────────────────────────────────────────────────────────────────────────

export interface AnnouncementAction {
  label: string;
  href: string;
}

export interface AnnouncementParts {
  lead: string;
  actions: AnnouncementAction[];
  note: string;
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

export function splitAnnouncementBody(
  item: Pick<Announcement, "body_md" | "link_label" | "link_url">,
): AnnouncementParts {
  const lead: string[] = [];
  const note: string[] = [];
  const actions: AnnouncementAction[] = [];
  let phase: "lead" | "actions" | "note" = "lead";

  for (const line of item.body_md.split("\n")) {
    const match = phase === "note" ? null : ACTION_LINE.exec(line);
    if (match && isTileTarget(match[2])) {
      phase = "actions";
      actions.push({ label: match[1].trim(), href: match[2] });
      continue;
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
  return { lead: lead.join("\n").trim(), actions, note: note.join("\n").trim() };
}

/** A drawing that belongs to one subject (see `announcementArt`). */
export type AnnouncementArt = "comprehensive-search";

/**
 * Page a message links to → the drawing it gets. Messages share one layout, so
 * a drawing must not land on a message that is not about it (the first
 * message, «طوّرنا ريحان: أسرع وأدق», is still unread for new paid users and
 * pops up). To give a future subject a drawing: add its page here and draw it
 * in `AnnouncementArt.tsx`. No DB column.
 */
const ART_BY_PAGE: ReadonlyMap<string, AnnouncementArt> = new Map([
  ["/learn/comprehensive-search", "comprehensive-search"],
]);

/**
 * The drawing for a message, or null (→ the generic small icon). Decided by
 * the pages its BODY links to — query and hash ignored. The link button
 * (`link_url`) does not count.
 */
export function announcementArt(item: Pick<Announcement, "body_md">): AnnouncementArt | null {
  const bodyLink = /\]\(\s*([^\s)]+)/g; // every markdown link target: `](target`
  let match: RegExpExecArray | null;
  while ((match = bodyLink.exec(item.body_md)) !== null) {
    const page = match[1].split(/[?#]/)[0].replace(/(.)\/+$/, "$1");
    const art = ART_BY_PAGE.get(page);
    if (art) return art;
  }
  return null;
}
