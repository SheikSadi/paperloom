import { safeHref } from "./safe-url";

export const COPY_IMAGE_WIDTH = 720;
export const COPY_IMAGE_WIDE = 880;
export const COPY_IMAGE_PADDING = 28;
export const COPY_IMAGE_MIN_SCALE = 0.68;
export const COPY_IMAGE_MAX_HEIGHT = 3200;
export const COPY_IMAGE_BACKGROUND = "#f6f1e7";

export const COPY_IMAGE_RATIOS = [
  { id: "16:9", width: 16, height: 9 },
  { id: "4:3", width: 4, height: 3 },
  { id: "1:1", width: 1, height: 1 },
  { id: "4:5", width: 4, height: 5 },
  { id: "3:4", width: 3, height: 4 },
  { id: "9:16", width: 9, height: 16 },
] as const;

export type CopyImageRatioId = (typeof COPY_IMAGE_RATIOS)[number]["id"] | "tall";

export type CopyImageLayout = {
  canvasWidth: number;
  canvasHeight: number;
  contentWidth: number;
  scale: number;
  ratio: CopyImageRatioId;
  padded: boolean;
  scaled: boolean;
};

export type CopyFeedback = {
  tone: "ok" | "warn" | "error";
  message: string;
};

export type ImageCopyResult = "copied" | "shared" | "downloaded" | "preview";

const DROP_TAGS = new Set(["script", "style", "iframe", "object", "embed", "link", "meta", "noscript"]);

export function shouldShowAssistantCopy(opts: {
  role: string;
  content: string;
  streaming: boolean;
  isLastMessage: boolean;
}): boolean {
  if (opts.role !== "assistant") return false;
  if (!opts.content.trim()) return false;
  if (opts.streaming && opts.isLastMessage) return false;
  return true;
}

export function markdownForCopy(text: string): string {
  return text.replace(/\s+$/u, "");
}

export function chooseCopyImageLayout(opts: {
  contentHeight: number;
  wide?: boolean;
}): CopyImageLayout {
  const contentWidth = opts.wide ? COPY_IMAGE_WIDE : COPY_IMAGE_WIDTH;
  const canvasWidth = contentWidth + COPY_IMAGE_PADDING * 2;
  const naturalHeight = Math.max(1, Math.ceil(opts.contentHeight)) + COPY_IMAGE_PADDING * 2;
  const candidates = COPY_IMAGE_RATIOS.map((ratio) => ({
    id: ratio.id,
    height: Math.round((canvasWidth * ratio.height) / ratio.width),
  })).sort((a, b) => a.height - b.height);

  const fit = candidates.find((candidate) => candidate.height >= naturalHeight);
  if (fit) {
    return {
      canvasWidth,
      canvasHeight: fit.height,
      contentWidth,
      scale: 1,
      ratio: fit.id,
      padded: fit.height > naturalHeight,
      scaled: false,
    };
  }

  const cap = candidates[candidates.length - 1];
  if (!cap) {
    return {
      canvasWidth,
      canvasHeight: naturalHeight,
      contentWidth,
      scale: 1,
      ratio: "tall",
      padded: false,
      scaled: false,
    };
  }

  const scaleToCap = cap.height / naturalHeight;
  if (scaleToCap >= COPY_IMAGE_MIN_SCALE) {
    return {
      canvasWidth,
      canvasHeight: cap.height,
      contentWidth,
      scale: scaleToCap,
      ratio: cap.id,
      padded: false,
      scaled: true,
    };
  }

  const readableHeight = Math.round(naturalHeight * COPY_IMAGE_MIN_SCALE);
  if (readableHeight <= COPY_IMAGE_MAX_HEIGHT) {
    return {
      canvasWidth,
      canvasHeight: readableHeight,
      contentWidth,
      scale: COPY_IMAGE_MIN_SCALE,
      ratio: "tall",
      padded: false,
      scaled: true,
    };
  }

  return {
    canvasWidth,
    canvasHeight: COPY_IMAGE_MAX_HEIGHT,
    contentWidth,
    scale: COPY_IMAGE_MAX_HEIGHT / naturalHeight,
    ratio: "tall",
    padded: false,
    scaled: true,
  };
}

export function answerPlainText(root: HTMLElement): string {
  const clone = root.cloneNode(true) as HTMLElement;
  prepareAnswerClone(clone);
  const text = (clone.innerText || clone.textContent || "").replace(/\u00a0/g, " ");
  return text.replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
}

export function serializeAnswerHtml(root: HTMLElement): string {
  const clone = root.cloneNode(true) as HTMLElement;
  prepareAnswerClone(clone);
  sanitizeTree(clone);
  inlineAnswerStyles(clone);
  const wrapper = root.ownerDocument.createElement("div");
  wrapper.setAttribute(
    "style",
    "font-family: Palatino, 'Iowan Old Style', Georgia, serif; font-size: 16px; line-height: 1.55; color: #1c1915;",
  );
  while (clone.firstChild) wrapper.appendChild(clone.firstChild);
  return wrapper.outerHTML;
}

export function clipboardHtmlDocument(fragment: string): string {
  return `<!DOCTYPE html><html><body><!--StartFragment-->${fragment}<!--EndFragment--></body></html>`;
}

export async function writeClipboardText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  fallbackCopyText(text);
}

export async function writeClipboardRichText(html: string, plain: string): Promise<"rich" | "plain"> {
  const htmlDoc = clipboardHtmlDocument(html);
  if (navigator.clipboard?.write && typeof ClipboardItem !== "undefined") {
    try {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/html": new Blob([htmlDoc], { type: "text/html" }),
          "text/plain": new Blob([plain], { type: "text/plain" }),
        }),
      ]);
      return "rich";
    } catch {
      try {
        await navigator.clipboard.write([
          new ClipboardItem({
            "text/html": Promise.resolve(new Blob([htmlDoc], { type: "text/html" })),
            "text/plain": Promise.resolve(new Blob([plain], { type: "text/plain" })),
          }),
        ]);
        return "rich";
      } catch {
        /* Fall through to plain text. */
      }
    }
  }
  await writeClipboardText(plain);
  return "plain";
}

export function pngFileFromBlob(blob: Blob, filename = "paperloom-response.png"): File {
  return new File([blob], filename, { type: "image/png" });
}

export function canSharePngFile(file: File = pngFileFromBlob(new Blob(["png"], { type: "image/png" }))): boolean {
  if (typeof navigator === "undefined" || typeof navigator.share !== "function") return false;
  if (typeof navigator.canShare !== "function") return false;
  try {
    return navigator.canShare({ files: [file] });
  } catch {
    return false;
  }
}

export function prefersTouchImageFallback(
  media: Pick<Window, "matchMedia"> | null = typeof window === "undefined" ? null : window,
): boolean {
  if (!media?.matchMedia) return false;
  return media.matchMedia("(pointer: coarse)").matches || media.matchMedia("(max-width: 767px)").matches;
}

export async function writeClipboardPng(blob: Blob): Promise<"copied" | "failed"> {
  if (navigator.clipboard?.write && typeof ClipboardItem !== "undefined") {
    try {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
      return "copied";
    } catch {
      try {
        await navigator.clipboard.write([
          new ClipboardItem({ "image/png": Promise.resolve(blob) }),
        ]);
        return "copied";
      } catch {
        /* Fall through to the share/download path. */
      }
    }
  }
  return "failed";
}

export async function sharePngFile(blob: Blob): Promise<"shared" | "cancelled" | "failed"> {
  const file = pngFileFromBlob(blob);
  if (!canSharePngFile(file)) return "failed";
  try {
    await navigator.share({ files: [file], title: "PaperLoom response" });
    return "shared";
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") return "cancelled";
    return "failed";
  }
}

export async function fallbackImageCopy(blob: Blob): Promise<Exclude<ImageCopyResult, "copied">> {
  if (prefersTouchImageFallback()) {
    const shared = await sharePngFile(blob);
    if (shared === "shared") return "shared";
    if (shared === "cancelled") return "preview";
  }
  try {
    downloadBlob(blob, "paperloom-response.png");
    return prefersTouchImageFallback() ? "preview" : "downloaded";
  } catch {
    return "preview";
  }
}

export async function writeClipboardPngPromise(blobPromise: Promise<Blob>): Promise<ImageCopyResult> {
  if (navigator.clipboard?.write && typeof ClipboardItem !== "undefined") {
    try {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": blobPromise })]);
      return "copied";
    } catch {
      /* Gesture may have expired, or the browser rejected a promise payload. */
    }
  }
  try {
    const blob = await blobPromise;
    if ((await writeClipboardPng(blob)) === "copied") return "copied";
    return await fallbackImageCopy(blob);
  } catch (error) {
    throw error instanceof Error ? error : new Error("Could not copy the response image.");
  }
}

export function imageCopyFeedback(result: ImageCopyResult): CopyFeedback {
  if (result === "copied") return { tone: "ok", message: "Copied image" };
  if (result === "shared") return { tone: "ok", message: "Opened the share sheet for the image" };
  if (result === "downloaded") {
    return { tone: "warn", message: "This browser could not copy the image, so the PNG was downloaded." };
  }
  return {
    tone: "warn",
    message: "This browser could not copy the image. Long-press the preview to save or copy it.",
  };
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function fallbackCopyText(text: string): void {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.left = "-9999px";
  document.body.appendChild(area);
  area.select();
  const ok = document.execCommand("copy");
  area.remove();
  if (!ok) throw new Error("Clipboard is not available in this browser.");
}

function prepareAnswerClone(clone: HTMLElement): void {
  clone.querySelectorAll(".katex-mathml").forEach((node) => node.remove());
  clone.querySelectorAll("button.cite").forEach((button) => {
    const chip = clone.ownerDocument.createElement("span");
    chip.className = "cite";
    chip.textContent = button.textContent;
    button.replaceWith(chip);
  });
}

function sanitizeTree(root: HTMLElement): void {
  for (const node of [...root.querySelectorAll("*")]) {
    if (DROP_TAGS.has(node.tagName.toLowerCase())) node.remove();
  }

  const elements = [root, ...root.querySelectorAll("*")];
  for (const element of elements) {
    for (const attr of [...element.attributes]) {
      const name = attr.name.toLowerCase();
      if (name.startsWith("on") || name === "srcdoc") {
        element.removeAttribute(attr.name);
        continue;
      }
      if (name === "href") {
        const safe = safeHref(attr.value);
        if (!safe) element.removeAttribute("href");
        else element.setAttribute("href", safe);
      }
      if (name === "src" && !attr.value.startsWith("data:")) {
        element.removeAttribute("src");
      }
    }
  }
}

function inlineAnswerStyles(root: HTMLElement): void {
  root.querySelectorAll("h1,h2,h3,h4,h5,h6").forEach((node) => {
    setStyle(node, "margin: 0.95rem 0 0.4rem; font-weight: 600; line-height: 1.3; color: #1c1915;");
  });
  root.querySelectorAll("p,ul,ol,blockquote,pre,table").forEach((node) => {
    appendStyle(node, "margin: 0.55rem 0;");
  });
  root.querySelectorAll("ul").forEach((node) => setStyle(node, "padding-left: 1.25rem;"));
  root.querySelectorAll("ol").forEach((node) => setStyle(node, "padding-left: 1.25rem;"));
  root.querySelectorAll("a").forEach((node) => {
    setStyle(node, "color: #a33b24; text-decoration: underline;");
  });
  root.querySelectorAll("blockquote").forEach((node) => {
    setStyle(node, "padding: 0.1rem 0 0.1rem 0.85rem; border-left: 3px solid #e0c2b4; color: #6d6458;");
  });
  root.querySelectorAll("code").forEach((node) => {
    if (node.parentElement?.tagName.toLowerCase() === "pre") {
      setStyle(node, "font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.86em;");
      return;
    }
    setStyle(
      node,
      "font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.86em; background: #efe8da; padding: 0.08em 0.32em;",
    );
  });
  root.querySelectorAll("pre").forEach((node) => {
    setStyle(node, "padding: 0.7rem 0.8rem; background: #efe8da; border: 1px solid #d9d0c0;");
  });
  root.querySelectorAll("table").forEach((node) => {
    setStyle(node, "border-collapse: collapse; width: 100%;");
  });
  root.querySelectorAll("th,td").forEach((node) => {
    setStyle(node, "border: 1px solid #d9d0c0; padding: 0.3rem 0.5rem; text-align: left;");
  });
  root.querySelectorAll("th").forEach((node) => {
    appendStyle(node, "background: #efe8da; font-weight: 600;");
  });
  root.querySelectorAll(".cite").forEach((node) => {
    setStyle(
      node,
      "display: inline-block; margin: 0 0.15rem; padding: 0 0.35rem; border-radius: 999px; background: #f3e2da; color: #a33b24; font-size: 0.78em; font-weight: 600; white-space: nowrap;",
    );
  });
}

function setStyle(node: Element, style: string): void {
  node.setAttribute("style", style);
}

function appendStyle(node: Element, style: string): void {
  const current = node.getAttribute("style");
  node.setAttribute("style", current ? `${current} ${style}` : style);
}
