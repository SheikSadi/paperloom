"use client";

import { Component, type ReactNode } from "react";
import Markdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { splitCitations } from "@/lib/citations";
import { prepareAssistantMarkdown } from "@/lib/prepare-markdown";
import { rehypeCitations } from "@/lib/rehype-citations";
import { safeHref } from "@/lib/safe-url";

function CiteButton({
  page,
  label,
  onJump,
}: {
  page: number;
  label: string;
  onJump: (page: number) => void;
}) {
  return (
    <button type="button" className="cite" aria-label={`Jump to page ${page}`} onClick={() => onJump(page)}>
      {label}
    </button>
  );
}

export function PlainCitedText({
  text,
  onJump,
  pageCount,
}: {
  text: string;
  onJump: (page: number) => void;
  pageCount?: number;
}) {
  return (
    <div className="answer font-display text-[1.05rem] leading-7" data-answer-root="">
      {splitCitations(text, pageCount).map((segment, index, segments) => {
        if (segment.type === "cite") {
          const next = segments[index + 1];
          const punct =
            next?.type === "text" && /^[.,;:!?)]/.test(next.value) ? next.value[0] : "";
          return (
            <span key={`${segment.page}-${index}`} className={punct ? "cite-keep" : undefined}>
              <CiteButton page={segment.page} label={segment.label} onJump={onJump} />
              {punct}
            </span>
          );
        }
        const previous = segments[index - 1];
        const value =
          previous?.type === "cite" && /^[.,;:!?)]/.test(segment.value)
            ? segment.value.slice(1)
            : segment.value;
        if (!value) return null;
        return (
          <span key={`t-${index}`} className="whitespace-pre-wrap">
            {value}
          </span>
        );
      })}
    </div>
  );
}

class MarkdownGuard extends Component<
  { text: string; fallback: ReactNode; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidUpdate(prev: { text: string }) {
    if (prev.text !== this.props.text && this.state.failed) {
      this.setState({ failed: false });
    }
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

export function CitedText({
  text,
  onJump,
  pageCount,
}: {
  text: string;
  onJump: (page: number) => void;
  pageCount?: number;
}) {
  const fallback = <PlainCitedText text={text} onJump={onJump} pageCount={pageCount} />;
  return (
    <MarkdownGuard text={text} fallback={fallback}>
      <div className="answer font-display text-[1.05rem] leading-7" data-answer-root="">
        <Markdown
          skipHtml
          remarkPlugins={[remarkGfm, remarkMath]}
          rehypePlugins={[
            rehypeKatex,
            [rehypeCitations, { pageCount }],
          ]}
          components={{
            a({ href, children }) {
              const safe = safeHref(href);
              if (!safe) return <span>{children}</span>;
              const external = /^https?:/i.test(safe);
              return (
                <a href={safe} {...(external ? { target: "_blank", rel: "noopener noreferrer" } : {})}>
                  {children}
                </a>
              );
            },
            img({ alt }) {
              const label = typeof alt === "string" && alt.trim() ? alt.trim() : "image";
              return <span>{`[image: ${label}]`}</span>;
            },
            table({ children }) {
              return (
                <div className="answer-table">
                  <table>{children}</table>
                </div>
              );
            },
            button({ children, node: _node, ...props }) {
              const data = props as typeof props & { "data-cite"?: string; "data-page"?: string };
              const page = Number(data["data-page"]);
              if (data["data-cite"] && Number.isInteger(page) && page > 0) {
                const label = typeof children === "string" ? children : `p. ${page}`;
                return <CiteButton page={page} label={label} onJump={onJump} />;
              }
              return (
                <button type="button" {...props}>
                  {children}
                </button>
              );
            },
          }}
        >
          {prepareAssistantMarkdown(text)}
        </Markdown>
      </div>
    </MarkdownGuard>
  );
}
