"use client";

import { memo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { CodeBlock } from "@/features/chat/components/code-block";
import { CitationChip } from "@/features/chat/components/sources";
import type { SourceRef } from "@/lib/api-client";
import { cn } from "@/lib/utils";

const CITE_PREFIX = "#nx-cite-";

/**
 * Turns bare `[n]` citation markers into links (`[n](#nx-cite-n)`) so the
 * renderer can replace them with citation chips. Code fences and inline
 * code are left untouched.
 */
function injectCitations(content: string, sourceCount: number): string {
  if (sourceCount === 0) return content;
  const parts = content.split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g);
  return parts
    .map((part) => {
      if (part.startsWith("`")) return part;
      return part.replace(/\[(\d{1,2})\](?!\()/g, (match, digits: string) => {
        const index = Number(digits);
        return index >= 1 && index <= sourceCount
          ? `[${digits}](${CITE_PREFIX}${digits})`
          : match;
      });
    })
    .join("");
}

interface MarkdownProps {
  content: string;
  streaming?: boolean;
  className?: string;
  sources?: SourceRef[];
  onOpenSource?: (source: SourceRef) => void;
}

function MarkdownImpl({
  content,
  streaming = false,
  className,
  sources,
  onOpenSource,
}: MarkdownProps) {
  // Restored backend messages carry `sources: null` (not undefined), so a
  // default parameter won't cover it — coerce explicitly.
  const safeSources = sources ?? [];
  const processed = injectCitations(content, safeSources.length);

  return (
    <div
      className={cn(
        "min-w-0 space-y-3 text-[13.5px] leading-[1.7] text-foreground/95",
        "[&_h1]:font-display [&_h1]:text-xl [&_h1]:font-semibold [&_h1]:tracking-tight",
        "[&_h2]:font-display [&_h2]:text-lg [&_h2]:font-semibold [&_h2]:tracking-tight",
        "[&_h3]:text-[15px] [&_h3]:font-semibold",
        "[&_h1]:mt-5 [&_h2]:mt-5 [&_h3]:mt-4",
        "[&_ul]:list-disc [&_ol]:list-decimal [&_ul]:pl-5 [&_ol]:pl-5 [&_li]:my-1",
        "[&_blockquote]:border-l-2 [&_blockquote]:border-primary/50 [&_blockquote]:pl-3 [&_blockquote]:text-muted-foreground",
        "[&_hr]:border-border",
        "[&_table]:w-full [&_table]:border-collapse [&_th]:border [&_th]:border-border [&_th]:bg-surface [&_th]:px-2.5 [&_th]:py-1.5 [&_th]:text-left [&_th]:text-xs [&_td]:border [&_td]:border-border [&_td]:px-2.5 [&_td]:py-1.5",
        "[&_strong]:font-semibold [&_strong]:text-foreground",
        className,
      )}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          pre: ({ children }) => <>{children}</>,
          code: ({ className: codeClass, children }) => {
            const match = /language-(\w+)/.exec(codeClass ?? "");
            const text = String(children).replace(/\n$/, "");
            if (!match && !text.includes("\n")) {
              return (
                <code className="rounded border bg-surface px-1.5 py-0.5 font-mono text-[12px] text-nexus-cyan">
                  {text}
                </code>
              );
            }
            return (
              <CodeBlock
                code={text}
                language={match?.[1] ?? "text"}
                streaming={streaming}
              />
            );
          },
          a: ({ href, children }) => {
            if (href?.startsWith(CITE_PREFIX)) {
              const index = Number(href.slice(CITE_PREFIX.length));
              return (
                <CitationChip
                  index={index}
                  source={safeSources[index - 1]}
                  onOpen={onOpenSource}
                />
              );
            }
            return (
              <a
                href={href}
                target="_blank"
                rel="noreferrer noopener"
                className="text-primary underline decoration-primary/40 underline-offset-4 transition-colors hover:decoration-primary"
              >
                {children}
              </a>
            );
          },
        }}
      >
        {processed}
      </ReactMarkdown>
    </div>
  );
}

export const Markdown = memo(MarkdownImpl);
