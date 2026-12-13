"use client";

import { memo, useMemo, isValidElement, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeHighlight from "rehype-highlight";
import { cn } from "@/lib/utils";
import { CodeBlock } from "@/components/chat/CodeBlock";
import { CitationMarker } from "@/components/chat/CitationMarker";
import { wiChipClassName } from "@/components/workspace/WiBadge";
import { remarkCitations } from "@/lib/markdown/remark-citations";
import { remarkFileRefs } from "@/lib/markdown/remark-file-refs";
import {
  remarkWiLinks,
  wiLinkAriaLabel,
  wiSeqFromProperties,
  type WiLinks,
} from "@/lib/markdown/remark-wi-links";
import { slugifyHeading } from "@/lib/markdown/headings";

/**
 * Flatten a React node tree (a heading's children) to a plain text string so
 * we can derive a deterministic anchor id. Citation markers render as
 * ``<CitationMarker>`` elements with no text children, so they contribute
 * nothing — which matches ``extractHeadings`` stripping ``[n]`` markers.
 * Emphasis (``<strong>``/``<em>``) and links collapse to their inner text,
 * again matching the raw-markdown cleaning in ``extractHeadings``.
 */
function flattenChildrenToText(children: ReactNode): string {
  if (children == null || typeof children === "boolean") return "";
  if (typeof children === "string") return children;
  if (typeof children === "number") return String(children);
  if (Array.isArray(children)) {
    return children.map(flattenChildrenToText).join("");
  }
  if (isValidElement(children)) {
    const props = children.props as { children?: ReactNode };
    return flattenChildrenToText(props.children);
  }
  return "";
}

/** Anchor id for a heading when ``headingAnchors`` is on; undefined otherwise. */
function headingId(
  enabled: boolean,
  children: ReactNode,
): string | undefined {
  if (!enabled) return undefined;
  const slug = slugifyHeading(flattenChildrenToText(children));
  return slug || undefined;
}

// Import highlight.js dark theme
import "highlight.js/styles/github-dark.css";

interface MarkdownRendererProps {
  content: string;
  className?: string;
  /**
   * When set, ``[n]`` markers inside text nodes become clickable
   * ``<CitationMarker>`` buttons. Omitting the prop (or passing undefined)
   * leaves citations as plain text — used for messages without artifacts
   * or other non-deep_search content.
   */
  onCitationClick?: (n: number) => void;
  /**
   * When set, each ``[n]`` renders as whatever this returns instead of the
   * plain ``<CitationMarker>`` (it wins over ``onCitationClick``). A reply
   * built from a prior report uses it to open the quote behind the number.
   * Keep it identity-stable: it is a memo dependency.
   */
  renderCitation?: (n: number) => ReactNode;
  /**
   * When set, each file-ref tag of a report (``[F1·S7]`` / ``[F1]``,
   * ``remarkFileRefs``) renders as whatever this returns for its canonical ref
   * (``"F1.S7"`` / ``"F1"``) — ``null`` hides it. Omitted → the tag stays as
   * the text it was written as. Keep it identity-stable: it is a memo
   * dependency.
   */
  renderFileRef?: (ref: string) => ReactNode;
  /**
   * When set, a card alias in the text (``WI-3`` / ``WI_3``,
   * ``remarkWiLinks``) becomes an in-app link that opens that card — only
   * when ``resolve`` finds it; otherwise it stays plain text. Code and the
   * text of existing links are never rewritten. Omitted → the parse is
   * unchanged. Only the report viewer sets it, never a chat bubble. Keep it
   * identity-stable: it is a memo dependency.
   */
  wiLinks?: WiLinks;
  /**
   * Opt-in: when true, ``h1..h6`` render with a deterministic
   * ``id={slugifyHeading(text)}`` + ``scroll-mt-24`` so TOC anchor jumps land
   * below the sticky header. Default off → chat rendering is byte-identical.
   * Only the مدونة article view (and other anchored reading surfaces) sets it.
   */
  headingAnchors?: boolean;
  /**
   * Reading-surface type scale: body + list items on `text-read` (18px/1.7
   * desktop, 17px phone), editorial heading ladder, wider paragraph gaps. For
   * long-form pages — مدونة, library bodies, guides, AI summaries. Defaults to
   * `headingAnchors` (an anchored surface is always a reading surface); chat
   * leaves both off and renders byte-identically.
   */
  prose?: boolean;
  /**
   * Streaming hot path: skip the rehype-highlight pass — it is the most
   * expensive plugin and its output is discarded on the next reveal frame.
   * The settled message re-renders once with the full chain.
   */
  streaming?: boolean;
}

function buildMarkdownComponents(
  onCitationClick: ((n: number) => void) | undefined,
  renderCitation: ((n: number) => ReactNode) | undefined,
  headingAnchors: boolean,
  reading: boolean,
  renderFileRef?: (ref: string) => ReactNode,
  wiLinks?: WiLinks,
): Components {
  return {
    // --- Card aliases (WI-3 / WI_3) — ``remarkWiLinks`` (registered only
    // with ``wiLinks``) emits one ``<abbr data-wi="3">`` per alias; its text
    // child is the alias as written. A card the conversation does not have
    // (deleted, or a wrong alias) prints that text: never a dead link.
    abbr({ node, children }) {
      const seq = wiSeqFromProperties(
        (node as { properties?: Record<string, unknown> } | undefined)
          ?.properties,
      );
      const itemId = wiLinks && seq != null ? wiLinks.resolve(seq) : null;
      if (!wiLinks || seq == null || !itemId) return <>{children}</>;
      return (
        <button
          type="button"
          // An isolated LTR island, as ``CitationMarker`` does, so «WI-1»
          // never reads «1-WI» between Arabic words.
          dir="ltr"
          style={{ unicodeBidi: "isolate" }}
          onClick={() => wiLinks.open(itemId)}
          aria-label={wiLinkAriaLabel(seq)}
          // The «WI-n» chip look (``WiBadge``, owner 12-13) — in the pane,
          // never a new tab.
          className={cn(wiChipClassName(true), "mx-0.5 align-baseline")}
        >
          {children}
        </button>
      );
    },

    // --- File refs ([F1·S7] / [F1]) — ``remarkFileRefs`` emits one
    // ``<data value="F1.S7">`` per ref; its text child is the tag as written.
    data({ node, children }) {
      const props = (node as { properties?: Record<string, unknown> } | undefined)
        ?.properties ?? {};
      const ref = typeof props.value === "string" ? props.value : "";
      if (!renderFileRef || !ref) return <>{children}</>;
      return <>{renderFileRef(ref)}</>;
    },

    // --- Citation markers ([n] / [n,m,...]) ---
    // The ``remarkCitations`` plugin (registered below) transforms the
    // mdast text nodes that contain citation tokens into ``<cite data-n="n">``
    // hast elements. react-markdown then dispatches each one here. This
    // works inside paragraphs, list items, table cells, blockquotes, bold
    // / italic / nested formatting — every container — because the
    // interception happens at the AST level, not at the per-container
    // component layer. Code-block contents are NOT touched (they live on
    // ``code`` mdast nodes' ``value``, never as text children).
    cite({ node, children }) {
      // Hast properties are camelized for HTML attrs but data-* attrs land
      // on ``properties`` keyed by the dash-cased form. Read defensively.
      const props = (node as { properties?: Record<string, unknown> } | undefined)
        ?.properties ?? {};
      const raw = (props["data-n"] ?? (props as Record<string, unknown>).dataN) as
        | string
        | number
        | undefined;
      const n =
        typeof raw === "number" ? raw : Number.parseInt(String(raw ?? ""), 10);
      if (!Number.isFinite(n) || n <= 0) {
        // Defensive: malformed cite. Render the inner text (if any) so we
        // don't blank-out user-visible content.
        return <>{children}</>;
      }
      if (renderCitation) return <>{renderCitation(n)}</>;
      return <CitationMarker n={n} onClick={onCitationClick} />;
    },

    // --- Code blocks & inline code ---
    pre({ children }) {
      // react-markdown wraps code blocks in <pre><code>. We intercept <pre>
      // and let the child <code> render via CodeBlock.
      return <>{children}</>;
    },

    code({ className, children, ...props }) {
      // Detect fenced code block by the presence of a language class
      const match = /language-(\w+)/.exec(className || "");
      const isBlock = match || (typeof children === "string" && children.includes("\n"));

      if (isBlock) {
        const language = match ? match[1] : undefined;
        const codeString = String(children).replace(/\n$/, "");
        return <CodeBlock language={language}>{codeString}</CodeBlock>;
      }

      // Inline code — render children directly (no citation rewrite here).
      return (
        <code
          className={cn(
            "rounded px-1.5 py-0.5 text-xs font-mono",
            "bg-muted/60 text-foreground",
            className
          )}
          dir="ltr"
          {...props}
        >
          {children}
        </code>
      );
    },

    // --- Tables ---
    table({ children }) {
      return (
        <div className="my-3 overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm border-collapse">{children}</table>
        </div>
      );
    },
    thead({ children }) {
      return <thead className="bg-muted/50">{children}</thead>;
    },
    th({ children }) {
      return (
        <th className="border-b border-border px-3 py-2 text-start font-semibold text-sm">
          {children}
        </th>
      );
    },
    td({ children }) {
      return (
        <td className="border-b border-border/50 px-3 py-2 text-sm">
          {children}
        </td>
      );
    },
    tr({ children }) {
      return <tr className="hover:bg-muted/30 transition-colors">{children}</tr>;
    },

    // --- Links ---
    a({ href, children }) {
      return (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className="text-primary underline underline-offset-2 hover:text-primary/80 transition-colors"
        >
          {children}
        </a>
      );
    },

    // --- Blockquotes ---
    blockquote({ children }) {
      return (
        <blockquote
          className={cn(
            "my-3 border-e-4 border-primary/30 pe-4 ps-0",
            "text-muted-foreground italic"
          )}
        >
          {children}
        </blockquote>
      );
    },

    // --- Lists ---
    ul({ children }) {
      return (
        <ul
          className={
            reading
              ? "my-4 list-disc pe-0 ps-0 me-6 ms-0 space-y-2"
              : "my-2 list-disc pe-0 ps-0 me-5 ms-0 space-y-1"
          }
        >
          {children}
        </ul>
      );
    },
    ol({ children, start }) {
      return (
        // CommonMark splits a numbered list at interruptions (and at the
        // streaming prefix/tail seam) and carries the resume number via
        // ``start`` — dropping it would restart every fragment at 1.
        <ol
          start={start}
          className={
            reading
              ? "my-4 list-decimal pe-0 ps-0 me-6 ms-0 space-y-2"
              : "my-2 list-decimal pe-0 ps-0 me-5 ms-0 space-y-1"
          }
        >
          {children}
        </ol>
      );
    },
    li({ children }) {
      return (
        <li className={reading ? "text-read" : "text-base leading-relaxed"}>
          {children}
        </li>
      );
    },

    // --- Headers ---
    // Two scales, switched on ``headingAnchors``:
    //   • OFF (default, chat) → the chat heading ladder. Every step is a full
    //     token apart (xl → lg → base → sm) and every step is BOLD, so a long
    //     answer's structure survives the phone type bump: before the mobile
    //     pass h2–h4 all rendered at or below the body size (`p` is
    //     `text-base`), which flattened three levels of legal structure into
    //     one. See .claude/plans/mobile_compatibility.md §1.4.
    //   • ON (مدونة article)  → larger EDITORIAL sizes + ``id`` anchor +
    //     ``scroll-mt-24`` so TOC jumps land below the sticky header.
    // ``id`` is undefined when off → React omits the attribute entirely.
    h1({ children }) {
      return (
        <h1
          id={headingId(headingAnchors, children)}
          className={
            reading
              ? "text-3xl font-bold mt-10 mb-4 text-foreground scroll-mt-24"
              : "text-xl font-bold mt-4 mb-2 text-foreground"
          }
        >
          {children}
        </h1>
      );
    },
    h2({ children }) {
      return (
        <h2
          id={headingId(headingAnchors, children)}
          className={
            reading
              ? "text-2xl font-bold mt-9 mb-3 text-foreground border-t border-border/40 pt-5 scroll-mt-24"
              : "text-lg font-bold mt-3 mb-1.5 text-foreground"
          }
        >
          {children}
        </h2>
      );
    },
    h3({ children }) {
      return (
        <h3
          id={headingId(headingAnchors, children)}
          className={
            reading
              ? "text-xl font-bold mt-7 mb-2.5 text-foreground scroll-mt-24"
              : "text-base font-bold mt-3 mb-1 text-foreground"
          }
        >
          {children}
        </h3>
      );
    },
    h4({ children }) {
      return (
        <h4
          id={headingId(headingAnchors, children)}
          className={
            reading
              ? "text-lg font-semibold mt-5 mb-2 text-foreground scroll-mt-24"
              : "text-sm font-bold mt-2 mb-1 text-foreground"
          }
        >
          {children}
        </h4>
      );
    },
    h5({ children }) {
      return (
        <h5
          id={headingId(headingAnchors, children)}
          className={
            reading
              ? "text-base font-semibold mt-4 mb-1.5 text-foreground scroll-mt-24"
              : "text-sm font-medium mt-2 mb-1 text-foreground"
          }
        >
          {children}
        </h5>
      );
    },
    h6({ children }) {
      return (
        <h6
          id={headingId(headingAnchors, children)}
          className={
            reading
              ? "text-base font-semibold mt-4 mb-1.5 text-muted-foreground scroll-mt-24"
              : "text-sm font-medium mt-2 mb-1 text-muted-foreground"
          }
        >
          {children}
        </h6>
      );
    },

    // --- Paragraphs ---
    p({ children }) {
      return (
        <p
          className={
            reading
              ? "text-read mb-5 last:mb-0"
              : "text-base leading-relaxed mb-2 last:mb-0"
          }
        >
          {children}
        </p>
      );
    },

    // --- Horizontal rules ---
    hr() {
      return <hr className="my-4 border-border" />;
    },

    // --- Strong & emphasis ---
    strong({ children }) {
      return <strong className="font-semibold">{children}</strong>;
    },
    em({ children }) {
      return <em className="italic">{children}</em>;
    },
  };
}

// ``remarkCitations`` runs AFTER ``remarkGfm`` so any GFM-specific text node
// shapes (e.g. inside table cells) are already in their final form before we
// split them on ``[n]`` tokens. ``remarkFileRefs`` (``[F1·S7]``) never matches
// what ``remarkCitations`` matches, so their order does not matter.
const remarkPlugins = [remarkGfm, remarkCitations, remarkFileRefs];
// ``remarkWiLinks`` runs last so it can skip the file-ref elements
// ``remarkFileRefs`` produced, as it skips every link (GFM autolinks too).
// Only the ``wiLinks`` surface gets it, so everywhere else the parse is
// exactly the three above.
const remarkPluginsWithWiLinks = [...remarkPlugins, remarkWiLinks];
const rehypePlugins = [rehypeHighlight];

export const MarkdownRenderer = memo(function MarkdownRenderer({
  content,
  className,
  onCitationClick,
  renderCitation,
  renderFileRef,
  wiLinks,
  headingAnchors,
  prose,
  streaming,
}: MarkdownRendererProps) {
  const reading = prose ?? headingAnchors ?? false;
  // Re-bind the component map only when the citation handlers or the
  // heading-anchor / reading toggles change. All are generally stable per
  // render, so this is cheap.
  const components = useMemo(
    () =>
      buildMarkdownComponents(
        onCitationClick,
        renderCitation,
        headingAnchors ?? false,
        reading,
        renderFileRef,
        wiLinks,
      ),
    [
      onCitationClick,
      renderCitation,
      headingAnchors,
      reading,
      renderFileRef,
      wiLinks,
    ],
  );

  return (
    <div
      className={cn(
        "markdown-content",
        reading ? "text-read" : "text-base leading-relaxed",
        // Ensure the markdown inherits the RTL direction from parent
        // but code blocks override to LTR via their own dir attribute
        className
      )}
    >
      <ReactMarkdown
        remarkPlugins={wiLinks ? remarkPluginsWithWiLinks : remarkPlugins}
        rehypePlugins={streaming ? undefined : rehypePlugins}
        components={components}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
});
