import { domToBlob } from "modern-screenshot";
import {
  COPY_IMAGE_BACKGROUND,
  COPY_IMAGE_MAX_DEVICE_PX,
  COPY_IMAGE_PADDING,
  COPY_IMAGE_PIXEL_RATIO,
  COPY_IMAGE_WIDE,
  COPY_IMAGE_WIDTH,
  copyImageExceedsSafeCanvas,
  planCopyImagePages,
  type CopyImagePage,
} from "./copy-response";

export type RenderedResponsePages = {
  blobs: Blob[];
  pages: CopyImagePage[];
};

export async function renderResponsePng(answer: HTMLElement): Promise<RenderedResponsePages> {
  if (typeof document === "undefined") {
    throw new Error("Image copy is only available in the browser.");
  }
  await document.fonts?.ready;

  const host = document.createElement("div");
  host.className = "copy-capture-host";
  host.setAttribute("aria-hidden", "true");
  document.body.appendChild(host);

  try {
    const clone = answer.cloneNode(true) as HTMLElement;
    prepareCaptureClone(clone);

    let contentWidth = COPY_IMAGE_WIDTH;
    let card = buildCard(clone, contentWidth);
    host.appendChild(card);
    if (clone.scrollWidth > contentWidth + 1) {
      contentWidth = COPY_IMAGE_WIDE;
      card.remove();
      card = buildCard(clone, contentWidth);
      host.appendChild(card);
    }

    const contentHeight = Math.max(card.scrollHeight - COPY_IMAGE_PADDING * 2, clone.scrollHeight);
    const pages = planCopyImagePages({
      contentHeight,
      wide: contentWidth === COPY_IMAGE_WIDE,
    });

    const blobs: Blob[] = [];
    let warmed = false;
    for (const page of pages) {
      if (copyImageExceedsSafeCanvas(page)) {
        throw new Error("The response image is too large for this browser.");
      }
      applyPageLayout(card, clone, page);
      blobs.push(await captureCard(card, page, !warmed));
      warmed = true;
    }
    return { blobs, pages };
  } finally {
    host.remove();
  }
}

function prepareCaptureClone(clone: HTMLElement): void {
  clone.querySelectorAll("button.cite").forEach((button) => {
    const chip = clone.ownerDocument.createElement("span");
    chip.className = "cite";
    chip.textContent = button.textContent;
    chip.style.whiteSpace = "nowrap";
    button.replaceWith(chip);
  });
  clone.querySelectorAll<HTMLElement>(".answer-table, .katex-display, pre").forEach((node) => {
    node.style.overflow = "visible";
    node.style.maxWidth = "none";
  });
}

function buildCard(clone: HTMLElement, contentWidth: number): HTMLDivElement {
  const card = document.createElement("div");
  card.className = "copy-capture-card";
  card.style.boxSizing = "border-box";
  card.style.width = `${contentWidth + COPY_IMAGE_PADDING * 2}px`;
  card.style.padding = `${COPY_IMAGE_PADDING}px`;
  card.style.background = COPY_IMAGE_BACKGROUND;
  card.style.color = "#1c1915";
  const frame = document.createElement("div");
  frame.className = "copy-capture-frame";
  frame.style.width = `${contentWidth}px`;
  frame.appendChild(clone);
  card.appendChild(frame);
  return card;
}

function applyPageLayout(card: HTMLDivElement, clone: HTMLElement, page: CopyImagePage): void {
  card.style.width = `${page.canvasWidth}px`;
  card.style.height = `${page.canvasHeight}px`;
  card.style.overflow = "hidden";
  card.style.display = "flex";
  card.style.alignItems = "flex-start";
  card.style.justifyContent = "center";
  const frame = card.querySelector<HTMLElement>(".copy-capture-frame");
  if (!frame) return;
  frame.style.width = `${page.contentWidth}px`;
  const transforms = [`translateY(${-page.offsetY * page.scale}px)`];
  if (page.scale !== 1) transforms.push(`scale(${page.scale})`);
  frame.style.transform = transforms.join(" ");
  frame.style.transformOrigin = "top center";
  clone.style.width = "100%";
}

async function captureCard(card: HTMLElement, page: CopyImagePage, warmFonts: boolean): Promise<Blob> {
  const options = {
    backgroundColor: COPY_IMAGE_BACKGROUND,
    width: page.canvasWidth,
    height: page.canvasHeight,
    scale: COPY_IMAGE_PIXEL_RATIO,
    maximumCanvasSize: COPY_IMAGE_MAX_DEVICE_PX,
    font: { preferredFormat: "woff2" as const },
  };
  if (warmFonts) await domToBlob(card, options);
  const blob = await domToBlob(card, options);
  await assertRenderedPng(blob, page);
  return blob;
}

async function assertRenderedPng(blob: Blob | null, page: CopyImagePage): Promise<void> {
  if (!blob || blob.size < 32) {
    throw new Error("Could not render the response image.");
  }
  if (typeof createImageBitmap !== "function") return;
  const bitmap = await createImageBitmap(blob);
  try {
    const expectedWidth = page.canvasWidth * COPY_IMAGE_PIXEL_RATIO;
    const expectedHeight = page.canvasHeight * COPY_IMAGE_PIXEL_RATIO;
    if (bitmap.width < 8 || bitmap.height < 8) {
      throw new Error("The response image came out blank.");
    }
    if (bitmap.width > COPY_IMAGE_MAX_DEVICE_PX || bitmap.height > COPY_IMAGE_MAX_DEVICE_PX) {
      throw new Error("The response image is too large for this browser.");
    }
    if (Math.abs(bitmap.width - expectedWidth) > 4 || Math.abs(bitmap.height - expectedHeight) > 4) {
      throw new Error("The response image did not match the planned size.");
    }
    const canvas = document.createElement("canvas");
    canvas.width = Math.min(bitmap.width, 64);
    canvas.height = Math.min(bitmap.height, 64);
    const context = canvas.getContext("2d");
    if (!context) return;
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
    let varied = false;
    for (let i = 4; i < pixels.length; i += 4) {
      if (pixels[i] !== pixels[0] || pixels[i + 1] !== pixels[1] || pixels[i + 2] !== pixels[2]) {
        varied = true;
        break;
      }
    }
    if (!varied) throw new Error("The response image came out blank.");
  } finally {
    bitmap.close();
  }
}
