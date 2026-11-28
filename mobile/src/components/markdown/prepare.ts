import { linkifyCitations, stripMarkdownImages } from "@contracts";

import { linkifyFileRefs } from "@/lib/markdown/file-refs";

// Pure (no RN imports) so it is unit-tested under node.

/** K1 — the shared preprocessing (same as the web): drop markdown images
 *  (cards live in the reader, never inline), then `[4،17]` →
 *  `[[4]](cite:4)[[17]](cite:17)` so the adapters route `cite:` links.
 *  `fileRefs` (a host renders file refs): first `[F3·S7]` →
 *  `[F3.S7](fileref:F3.S7)` — the two never match each other's tags. */
export function prepareMarkdown(content: string, fileRefs = false): string {
  const body = stripMarkdownImages(content);
  return linkifyCitations(fileRefs ? linkifyFileRefs(body) : body);
}
