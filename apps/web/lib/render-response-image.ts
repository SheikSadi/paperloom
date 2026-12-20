import { domToBlob } from "modern-screenshot";
import {
  COPY_IMAGE_BACKGROUND,
  COPY_IMAGE_PADDING,
  COPY_IMAGE_WIDE,
  COPY_IMAGE_WIDTH,
  chooseCopyImageLayout,
  type CopyImageLayout,
} from "./copy-response";

export async function renderResponsePng(answer: HTMLElement): Promise<{ blob: Blob; layout: CopyImageLayout }> {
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
    const layout = chooseCopyImageLayout({
      contentHeight,
      wide: contentWidth === COPY_IMAGE_WIDE,
    });
    applyLayout(card, clone, layout);

    const blob = await captureCard(card, layout);
    return { blob, layout };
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

function applyLayout(card: HTMLDivElement, clone: HTMLElement, layout: CopyImageLayout): void {
  card.style.width = `${layout.canvasWidth}px`;
  card.style.height = `${layout.canvasHeight}px`;
  card.style.overflow = "hidden";
  card.style.display = "flex";
  card.style.alignItems = "flex-start";
  card.style.justifyContent = "center";
  const frame = card.querySelector<HTMLElement>(".copy-capture-frame");
  if (!frame) return;
  frame.style.width = `${layout.contentWidth}px`;
  if (layout.scale !== 1) {
    frame.style.transform = `scale(${layout.scale})`;
    frame.style.transformOrigin = "top center";
  }
  clone.style.width = "100%";
}

async function captureCard(card: HTMLElement, layout: CopyImageLayout): Promise<Blob> {
  const options = {
    backgroundColor: COPY_IMAGE_BACKGROUND,
    width: layout.canvasWidth,
    height: layout.canvasHeight,
    scale: 2,
    font: { preferredFormat: "woff2" as const },
  };
  await domToBlob(card, options);
  const blob = await domToBlob(card, options);
  if (!blob || blob.size === 0) {
    throw new Error("Could not render the response image.");
  }
  return blob;
}
