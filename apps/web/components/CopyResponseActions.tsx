"use client";

import { useEffect, useRef, useState } from "react";
import {
  answerPlainText,
  clipboardFailureMessage,
  downloadBlob,
  imageCopyFeedback,
  markdownForCopy,
  serializeAnswerHtml,
  writeClipboardPngPromise,
  writeClipboardRichText,
  writeClipboardText,
  type CopyFeedback,
} from "@/lib/copy-response";
import { renderResponsePng } from "@/lib/render-response-image";

type CopyMode = "md" | "image" | "rich";

type DownloadItem = {
  url: string;
  filename: string;
  label: string;
};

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
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [downloads, setDownloads] = useState<DownloadItem[]>([]);
  const resetTimer = useRef<number | null>(null);
  const buttonRefs = useRef<Partial<Record<CopyMode, HTMLButtonElement | null>>>({});

  useEffect(() => {
    return () => {
      if (resetTimer.current) window.clearTimeout(resetTimer.current);
    };
  }, []);

  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      for (const item of downloads) URL.revokeObjectURL(item.url);
    };
  }, [previewUrl, downloads]);

  function flash(mode: CopyMode, next: CopyFeedback, hold = false) {
    setCopied(next.tone === "ok" ? mode : null);
    setFeedback(next);
    if (resetTimer.current) window.clearTimeout(resetTimer.current);
    if (hold) return;
    resetTimer.current = window.setTimeout(() => {
      setCopied(null);
      setFeedback(null);
    }, 2200);
  }

  function replaceDownloads(blobs: Blob[]) {
    setDownloads((current) => {
      for (const item of current) URL.revokeObjectURL(item.url);
      return blobs.map((blob, index) => ({
        url: URL.createObjectURL(blob),
        filename: blobs.length === 1 ? "paperloom-response.png" : `paperloom-response-${index + 1}.png`,
        label: blobs.length === 1 ? "Download PNG" : `Download page ${index + 1}`,
      }));
    });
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

      const rendered = await renderResponsePng(answer);
      const first = rendered.blobs[0];
      if (!first) throw new Error("Could not render the response image.");

      if (rendered.blobs.length > 1) {
        replaceDownloads(rendered.blobs);
        let copiedFirst = false;
        try {
          copiedFirst = (await writeClipboardPngPromise(Promise.resolve(first))) === "copied";
        } catch {
          copiedFirst = false;
        }
        for (const [index, blob] of rendered.blobs.entries()) {
          downloadBlob(blob, `paperloom-response-${index + 1}.png`);
        }
        flash(
          mode,
          {
            tone: "warn",
            message: copiedFirst
              ? `This answer is too long for one readable image. Page 1 of ${rendered.blobs.length} was copied; download every page below.`
              : `This answer is too long for one readable image. Download the ${rendered.blobs.length} pages below.`,
          },
          true,
        );
        return;
      }

      const blobPromise = Promise.resolve(first);
      const result = await writeClipboardPngPromise(blobPromise);
      if (result === "copied" || result === "shared") {
        replaceDownloads([]);
        setPreviewUrl((current) => {
          if (current) URL.revokeObjectURL(current);
          return null;
        });
      } else {
        replaceDownloads([first]);
        if (result === "preview") {
          setPreviewUrl((current) => {
            if (current) URL.revokeObjectURL(current);
            return URL.createObjectURL(first);
          });
        } else {
          setPreviewUrl((current) => {
            if (current) URL.revokeObjectURL(current);
            return null;
          });
        }
      }
      flash(mode, imageCopyFeedback(result), result === "preview" || result === "downloaded");
    } catch (error) {
      flash(mode, {
        tone: "error",
        message: clipboardFailureMessage(error, error instanceof Error ? error.message : "Copy failed."),
      });
    } finally {
      setBusy(null);
      buttonRefs.current[mode]?.focus();
    }
  }

  return (
    <div className="copy-actions">
      <div className="copy-action-row" role="group" aria-label="Copy this response">
        {(Object.keys(LABELS) as CopyMode[]).map((mode) => {
          const isCopied = copied === mode;
          const isBusy = busy === mode;
          return (
            <button
              key={mode}
              ref={(node) => {
                buttonRefs.current[mode] = node;
              }}
              type="button"
              className={`copy-action${isCopied ? " is-copied" : ""}`}
              title={TITLES[mode]}
              aria-label={isCopied ? `${LABELS[mode]}, copied` : LABELS[mode]}
              aria-disabled={busy !== null}
              onClick={() => {
                if (busy) return;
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
      {downloads.length ? (
        <div className="copy-download-row">
          {downloads.map((item) => (
            <a key={item.url} className="copy-action" href={item.url} download={item.filename}>
              {item.label}
            </a>
          ))}
        </div>
      ) : null}
      {previewUrl ? (
        <figure className="copy-image-preview">
          <img src={previewUrl} alt="Rendered assistant response" />
          <figcaption>Long-press the image to save or copy it.</figcaption>
          <button
            type="button"
            className="copy-action"
            onClick={() => {
              setPreviewUrl((current) => {
                if (current) URL.revokeObjectURL(current);
                return null;
              });
              setFeedback(null);
            }}
          >
            Dismiss preview
          </button>
        </figure>
      ) : null}
    </div>
  );
}
