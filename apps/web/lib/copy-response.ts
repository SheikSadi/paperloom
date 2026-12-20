import { safeHref } from "./safe-url";

export const COPY_IMAGE_WIDTH = 720;
export const COPY_IMAGE_WIDE = 880;
export const COPY_IMAGE_PADDING = 28;
export const COPY_IMAGE_MIN_SCALE = 0.68;
export const COPY_IMAGE_PIXEL_RATIO = 2;
export const COPY_IMAGE_MAX_DEVICE_PX = 4096;
export const COPY_IMAGE_MAX_HEIGHT = Math.floor(COPY_IMAGE_MAX_DEVICE_PX / COPY_IMAGE_PIXEL_RATIO);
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

export type CopyImagePage = CopyImageLayout & {
  index: number;
  pageCount: number;
  offsetY: number;
  endY: number;
};

export type ContentBreakBox = {
  top: number;
  bottom: number;
};

export type CopyFeedback = {
  tone: "ok" | "warn" | "error";
  message: string;
};

export type ImageCopyResult = "copied" | "shared" | "downloaded" | "preview" | "split";

const ALLOWED_TAGS = new Set([
  "a",
  "b",
  "blockquote",
  "br",
  "code",
  "div",
  "em",
  "g",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "hr",
  "i",
  "li",
  "line",
  "ol",
  "p",
  "path",
  "pre",
  "rect",
  "span",
  "strong",
  "sub",
  "sup",
  "svg",
  "table",
  "tbody",
  "td",
  "th",
  "thead",
  "tr",
  "ul",
]);

const ALLOWED_ATTRS = new Set([
  "aria-hidden",
  "class",
  "colspan",
  "d",
  "fill",
  "height",
  "href",
  "role",
  "rowspan",
  "stroke",
  "style",
  "viewbox",
  "width",
  "xmlns",
]);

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
  return {
    canvasWidth,
    canvasHeight: Math.min(readableHeight, COPY_IMAGE_MAX_HEIGHT),
    contentWidth,
    scale: COPY_IMAGE_MIN_SCALE,
    ratio: "tall",
    padded: false,
    scaled: true,
  };
}

export function copyImageExceedsSafeCanvas(layout: CopyImageLayout): boolean {
  return (
    layout.canvasWidth * COPY_IMAGE_PIXEL_RATIO > COPY_IMAGE_MAX_DEVICE_PX ||
    layout.canvasHeight * COPY_IMAGE_PIXEL_RATIO > COPY_IMAGE_MAX_DEVICE_PX
  );
}

export function planCopyImagePages(opts: {
  contentHeight: number;
  wide?: boolean;
  breaks?: ContentBreakBox[];
}): CopyImagePage[] {
  const contentHeight = Math.max(1, Math.ceil(opts.contentHeight));
  const single = chooseCopyImageLayout({ contentHeight, wide: opts.wide });
  const readableHeight = Math.round((contentHeight + COPY_IMAGE_PADDING * 2) * COPY_IMAGE_MIN_SCALE);
  const needsSplit = readableHeight > COPY_IMAGE_MAX_HEIGHT || copyImageExceedsSafeCanvas(single);
  if (!needsSplit) {
    return [{ ...single, index: 0, pageCount: 1, offsetY: 0, endY: contentHeight }];
  }

  const contentWidth = opts.wide ? COPY_IMAGE_WIDE : COPY_IMAGE_WIDTH;
  const canvasWidth = contentWidth + COPY_IMAGE_PADDING * 2;
  const pageCanvasHeight = Math.min(Math.round((canvasWidth * 16) / 9), COPY_IMAGE_MAX_HEIGHT);
  const sliceHeight = Math.max(1, pageCanvasHeight - COPY_IMAGE_PADDING * 2);
  const ranges = planPageRanges(opts.breaks ?? [], contentHeight, sliceHeight);
  return ranges.map((range, index) => {
    const pageContentHeight = Math.max(1, range.endY - range.offsetY);
    const fitted = chooseCopyImageLayout({ contentHeight: pageContentHeight, wide: opts.wide });
    const canvasHeight = Math.min(
      Math.max(fitted.canvasHeight, pageContentHeight + COPY_IMAGE_PADDING * 2),
      COPY_IMAGE_MAX_HEIGHT,
    );
    return {
      canvasWidth,
      canvasHeight,
      contentWidth,
      scale: 1,
      ratio: canvasHeight === pageCanvasHeight ? "9:16" : fitted.ratio,
      padded: canvasHeight > pageContentHeight + COPY_IMAGE_PADDING * 2,
      scaled: false,
      index,
      pageCount: ranges.length,
      offsetY: range.offsetY,
      endY: range.endY,
    };
  });
}

export function planPageRanges(
  breaks: ContentBreakBox[],
  contentHeight: number,
  pageInnerHeight: number,
): { offsetY: number; endY: number }[] {
  const height = Math.max(1, Math.ceil(contentHeight));
  const limit = Math.max(1, Math.floor(pageInnerHeight));
  const boxes = normalizeBreakBoxes(breaks.length ? breaks : fallbackLineBoxes(height), height);
  const ranges: { offsetY: number; endY: number }[] = [];
  let offsetY = 0;
  let guard = 0;
  while (offsetY < height && guard < 500) {
    guard += 1;
    const remainingBoxes = boxes.some((box) => box.bottom > offsetY + 0.5);
    if (!remainingBoxes) {
      if (ranges.length) ranges[ranges.length - 1]!.endY = height;
      else ranges.push({ offsetY, endY: height });
      break;
    }
    const pageLimit = offsetY + limit;
    let endY = offsetY;
    for (const box of boxes) {
      if (box.bottom <= offsetY + 0.5) continue;
      if (box.top < offsetY - 0.5) {
        endY = Math.max(endY, Math.min(height, Math.ceil(box.bottom)));
        continue;
      }
      if (box.bottom <= pageLimit + 0.5) {
        endY = Math.max(endY, Math.ceil(box.bottom));
        continue;
      }
      break;
    }
    if (endY <= offsetY) {
      const next = boxes.find((box) => box.bottom > offsetY + 0.5);
      if (next && next.bottom - next.top > limit + 0.5) {
        throw new Error("This response contains a block that cannot fit on one image page.");
      }
      endY = next ? Math.min(height, Math.ceil(next.bottom)) : height;
    }
    endY = Math.min(height, Math.max(endY, offsetY + 1));
    ranges.push({ offsetY, endY });
    offsetY = endY;
  }
  if (!ranges.length) ranges.push({ offsetY: 0, endY: height });
  const last = ranges[ranges.length - 1];
  if (last && last.endY < height) {
    const trailing = boxes.some((box) => box.bottom > last.endY + 0.5);
    if (!trailing || height - last.endY < 8) last.endY = height;
    else ranges.push({ offsetY: last.endY, endY: height });
  }
  return ranges;
}

export function rectsShareLine(a: ContentBreakBox, b: ContentBreakBox): boolean {
  const overlap = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
  if (overlap <= 0) return false;
  const smaller = Math.min(a.bottom - a.top, b.bottom - b.top);
  return smaller > 0 && overlap >= smaller * 0.4;
}

export function groupRectsIntoLines(rects: ContentBreakBox[]): ContentBreakBox[] {
  const sorted = [...rects]
    .filter((rect) => rect.bottom > rect.top)
    .sort((a, b) => a.top - b.top || a.bottom - b.bottom);
  const lines: ContentBreakBox[] = [];
  for (const rect of sorted) {
    const line = lines.find((candidate) => rectsShareLine(candidate, rect));
    if (line) {
      line.top = Math.min(line.top, rect.top);
      line.bottom = Math.max(line.bottom, rect.bottom);
    } else {
      lines.push({ top: rect.top, bottom: rect.bottom });
    }
  }
  return lines.sort((a, b) => a.top - b.top || a.bottom - b.bottom);
}

export function lineCrossesPageBoundary(
  breaks: ContentBreakBox[],
  pages: { offsetY: number; endY: number }[],
): boolean {
  for (const page of pages) {
    if (page.endY <= page.offsetY) return true;
    for (const box of breaks) {
      const startsOnPage = box.top >= page.offsetY - 0.5 && box.top < page.endY - 0.5;
      if (startsOnPage && box.bottom > page.endY + 0.5) return true;
    }
  }
  return false;
}

function fallbackLineBoxes(contentHeight: number): ContentBreakBox[] {
  const boxes: ContentBreakBox[] = [];
  for (let top = 0; top < contentHeight; top += 24) {
    boxes.push({ top, bottom: Math.min(contentHeight, top + 20) });
  }
  return boxes;
}

function normalizeBreakBoxes(breaks: ContentBreakBox[], contentHeight: number): ContentBreakBox[] {
  return breaks
    .map((box) => ({
      top: Math.max(0, box.top),
      bottom: Math.min(contentHeight, Math.max(box.top, box.bottom)),
    }))
    .filter((box) => box.bottom > box.top)
    .sort((a, b) => a.top - b.top || a.bottom - b.bottom);
}

export function clipboardFailureMessage(error: unknown, fallback: string): string {
  const name = error instanceof DOMException || error instanceof Error ? error.name : "";
  const message = error instanceof Error ? error.message : "";
  if (name === "NotAllowedError" || /denied|not allowed|permission/i.test(message)) {
    return "Clipboard permission was denied. Allow clipboard access and try again.";
  }
  return fallback;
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
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return;
    }
    fallbackCopyText(text);
  } catch (error) {
    throw new Error(clipboardFailureMessage(error, "Could not copy the Markdown."));
  }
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
  try {
    await writeClipboardText(plain);
    return "plain";
  } catch (error) {
    throw new Error(clipboardFailureMessage(error, "Could not copy the formatted response."));
  }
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
    return {
      tone: "warn",
      message: "This browser could not copy the image. Use Download PNG if the file did not save.",
    };
  }
  if (result === "split") {
    return {
      tone: "warn",
      message: "This answer is too long for one readable image. Page 1 was copied if the clipboard allowed it; download every page below.",
    };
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
    const tag = node.tagName.toLowerCase();
    if (!ALLOWED_TAGS.has(tag)) {
      node.replaceWith(...node.childNodes);
    }
  }

  const elements = [root, ...root.querySelectorAll("*")];
  for (const element of elements) {
    for (const attr of [...element.attributes]) {
      const name = attr.name.toLowerCase();
      if (!ALLOWED_ATTRS.has(name) || name.startsWith("on") || name === "srcdoc") {
        element.removeAttribute(attr.name);
        continue;
      }
      if (name === "href") {
        const safe = safeHref(attr.value);
        if (!safe) element.removeAttribute("href");
        else element.setAttribute("href", safe);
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
