"use client";

import { useEffect, useRef, useState } from "react";
import {
  answerPlainText,
  markdownForCopy,
  serializeAnswerHtml,
  writeClipboardPngPromise,
  writeClipboardRichText,
  writeClipboardText,
  type CopyFeedback,
} from "@/lib/copy-response";
import { renderResponsePng } from "@/lib/render-response-image";

type CopyMode = "md" | "image" | "rich";

const LABELS: Record<CopyMode, string> = {
  md: "Copy as MD",
  image: "Rendered image",
  rich: "Copy as rich text",
};

const TITLES: Record<CopyMode, string> = {
  md: "Copy the Markdown source",
  image: "Copy a PNG of the rendered response",
  rich: "Copy formatted text for documents",
};

export function CopyResponseActions({
  markdown,
  getAnswerElement,
}: {
  markdown: string;
  getAnswerElement: () => HTMLElement | null;
}) {
  const [busy, setBusy] = useState<CopyMode | null>(null);
  const [copied, setCopied] = useState<CopyMode | null>(null);
  const [feedback, setFeedback] = useState<CopyFeedback | null>(null);
  const resetTimer = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (resetTimer.current) window.clearTimeout(resetTimer.current);
    };
  }, []);

  function flash(mode: CopyMode, next: CopyFeedback) {
    setCopied(next.tone === "ok" ? mode : null);
    setFeedback(next);
    if (resetTimer.current) window.clearTimeout(resetTimer.current);
    resetTimer.current = window.setTimeout(() => {
      setCopied(null);
      setFeedback(null);
    }, 2200);
  }

  async function run(mode: CopyMode) {
    if (busy) return;
    setBusy(mode);
    setFeedback(null);
    try {
      if (mode === "md") {
        await writeClipboardText(markdownForCopy(markdown));
        flash(mode, { tone: "ok", message: "Copied Markdown" });
        return;
      }

      const answer = getAnswerElement();
      if (!answer) {
        flash(mode, { tone: "error", message: "Could not find the rendered response." });
        return;
      }

      if (mode === "rich") {
        const html = serializeAnswerHtml(answer);
        const plain = answerPlainText(answer) || markdownForCopy(markdown);
        const result = await writeClipboardRichText(html, plain);
        flash(
          mode,
          result === "rich"
            ? { tone: "ok", message: "Copied rich text" }
            : { tone: "warn", message: "Copied plain text; this browser could not copy HTML." },
        );
        return;
      }

      const blobPromise = renderResponsePng(answer).then((result) => result.blob);
      const result = await writeClipboardPngPromise(blobPromise);
      flash(
        mode,
        result === "copied"
          ? { tone: "ok", message: "Copied image" }
          : {
              tone: "warn",
              message: "This browser could not copy the image, so the PNG was downloaded.",
            },
      );
    } catch (error) {
      const message = error instanceof Error ? error.message : "Copy failed.";
      flash(mode, { tone: "error", message });
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="copy-actions">
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Copy this response">
        {(Object.keys(LABELS) as CopyMode[]).map((mode) => {
          const isCopied = copied === mode;
          const isBusy = busy === mode;
          return (
            <button
              key={mode}
              type="button"
              className={`copy-action${isCopied ? " is-copied" : ""}`}
              title={TITLES[mode]}
              aria-label={isCopied ? `${LABELS[mode]}, copied` : LABELS[mode]}
              disabled={busy !== null}
              onClick={() => {
                void run(mode);
              }}
            >
              {isBusy ? (mode === "image" ? "Rendering…" : "Copying…") : isCopied ? "Copied" : LABELS[mode]}
            </button>
          );
        })}
      </div>
      <p className={`copy-feedback${feedback ? ` is-${feedback.tone}` : ""}`} aria-live="polite">
        {feedback?.message ?? ""}
      </p>
    </div>
  );
}
