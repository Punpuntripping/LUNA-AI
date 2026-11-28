import { CITATION_RE, FILE_REF_TAG_RE, findFileRefTags } from "@contracts";

// «من مستنداتك» file-ref tags in a report body (`[F3·S7]` = section 7 of the
// conversation's file WI-3, `[F3]` = WI-3 as a whole) — the phone's version of
// the web's remark plugin (frontend/lib/markdown/remark-file-refs.ts). Pure (no
// RN imports) so it is unit-tested under node.
//
// Same approach as the library citations (`linkifyCitations` in @contracts):
// before the markdown is lexed, each tag becomes one markdown link per ref —
// `[F3·S7]` → `[F3.S7](fileref:F3.S7)` — and the renderer routes `fileref:`
// links to the host's chip (links.ts `linkTarget` → inline.tsx). The grammar is
// @contracts `findFileRefTags` (mirrors shared/workspace/file_refs.py): every
// tag carries letters, so a library `[4]` / `[4،17]` never matches here and
// `linkifyCitations` never matches a file tag (or the links made from one).

/** The link scheme a file ref is routed through (never a real URL). */
const SCHEME = "fileref:";

/** A canonical ref as `formatFileRef` writes it: `F3` or `F3.S7`, no zero lead. */
const CANONICAL = /^F[1-9]\d*(?:\.S[1-9]\d*)?$/;

/** `F3.S7` → `fileref:F3.S7`. */
export function fileRefHref(ref: string): string {
  return `${SCHEME}${ref}`;
}

/** `fileref:F3.S7` → `F3.S7`; anything else (or a non-canonical ref) → null. */
export function fileRefFromHref(href: string): string | null {
  const value = href.trim();
  if (!value.startsWith(SCHEME)) return null;
  const ref = value.slice(SCHEME.length);
  return CANONICAL.test(ref) ? ref : null;
}

/** Code fence opener/closer: ≥3 backticks or tildes (same rule as linkifyCitations). */
const FENCE = /^\s*(`{3,}|~{3,})/;

/** Inline code spans — same pattern as @contracts citations / plain-text. */
const CODE_SPAN = /(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)/g;

/** Private-use placeholder for a parked code span (never in real text). */
const PH_OPEN = "";
const PH_CLOSE = "";
const PH = /(\d+)/g;

/** Does a file-ref tag or a library citation start exactly at `index`? */
function startsWithMarker(str: string, index: number): boolean {
  for (const source of [FILE_REF_TAG_RE, CITATION_RE]) {
    const re = new RegExp(source.source, source.flags.replace("g", "") + "y");
    re.lastIndex = index;
    if (re.test(str)) return true;
  }
  return false;
}

function linkifyLine(line: string): string {
  const kept: string[] = [];
  const s = line.replace(CODE_SPAN, (m) => {
    kept.push(m);
    return `${PH_OPEN}${kept.length - 1}${PH_CLOSE}`;
  });

  const tags = findFileRefTags(s);
  let out = "";
  let last = 0;
  for (const tag of tags) {
    const before = tag.start > 0 ? s[tag.start - 1] : "";
    const after = s[tag.end] ?? "";
    // Leave markdown syntax alone (the web's remark plugin never sees these as
    // text): a link text `[F3·S7](…)` (also the links this makes, so a second
    // pass changes nothing), a reference link `[F3·S7][a]`, a definition
    // `[F3·S7]: url` (line start only), an escaped `\[F3]`, an image, and a tag
    // inside another bracket. Side-by-side tags `[F3·S7][F3·S9]` are NOT syntax.
    const syntax =
      after === "(" ||
      (after === "[" && !startsWithMarker(s, tag.end)) ||
      (after === ":" && /^\s{0,3}$/.test(s.slice(0, tag.start))) ||
      before === "\\" ||
      before === "!" ||
      before === "[";
    if (syntax) continue;
    out += s.slice(last, tag.start) + tag.refs.map((ref) => `[${ref}](${fileRefHref(ref)})`).join("");
    last = tag.end;
  }
  out += s.slice(last);

  return out.replace(PH, (_m, idx: string) => kept[Number(idx)] ?? "");
}

/**
 * Every file-ref tag of a markdown document as one link per ref:
 * `[F3·S7، F3·S9]` → `[F3.S7](fileref:F3.S7)[F3.S9](fileref:F3.S9)` (canonical
 * refs, so the link text is markdown-safe and holds no `|` — table rows stay
 * intact). Untouched: fenced code blocks, inline code spans, and tag-shaped text
 * that is already markdown syntax (see `linkifyLine`). Idempotent.
 *
 * Run it ONLY when a host renders file refs (the Markdown `renderFileRef`):
 * without one the web prints the tag as written, which is exactly what the
 * un-linkified markdown does.
 */
export function linkifyFileRefs(markdown: string): string {
  if (!markdown.includes("[")) return markdown;
  const lines = markdown.split("\n");
  let inFence = false;
  let fenceChar = "";
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const fence = FENCE.exec(line);
    if (fence) {
      const marker = fence[1][0];
      if (!inFence) {
        inFence = true;
        fenceChar = marker;
      } else if (marker === fenceChar) {
        inFence = false;
        fenceChar = "";
      }
      continue;
    }
    if (inFence || !line.includes("[")) continue;
    lines[i] = linkifyLine(line);
  }
  return lines.join("\n");
}
