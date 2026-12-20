import assert from "node:assert/strict";
import test from "node:test";
import { JSDOM } from "jsdom";
import {
  COPY_IMAGE_MAX_HEIGHT,
  COPY_IMAGE_MIN_SCALE,
  COPY_IMAGE_PADDING,
  COPY_IMAGE_WIDE,
  COPY_IMAGE_WIDTH,
  answerPlainText,
  canSharePngFile,
  chooseCopyImageLayout,
  clipboardFailureMessage,
  clipboardHtmlDocument,
  copyImageExceedsSafeCanvas,
  groupRectsIntoLines,
  imageCopyFeedback,
  markdownForCopy,
  lineCrossesPageBoundary,
  planCopyImagePages,
  planPageRanges,
  pngFileFromBlob,
  prefersTouchImageFallback,
  serializeAnswerHtml,
  shouldShowAssistantCopy,
} from "./copy-response";

function withDom(html: string): HTMLElement {
  const dom = new JSDOM(`<!doctype html><html><body>${html}</body></html>`);
  const root = dom.window.document.body.firstElementChild;
  assert.ok(root);
  return root as HTMLElement;
}

test("copy buttons show only on completed assistant responses", () => {
  assert.equal(
    shouldShowAssistantCopy({ role: "user", content: "Hello", streaming: false, isLastMessage: true }),
    false,
  );
  assert.equal(
    shouldShowAssistantCopy({ role: "assistant", content: "", streaming: true, isLastMessage: true }),
    false,
  );
  assert.equal(
    shouldShowAssistantCopy({
      role: "assistant",
      content: "Partial **answer",
      streaming: true,
      isLastMessage: true,
    }),
    false,
  );
  assert.equal(
    shouldShowAssistantCopy({
      role: "assistant",
      content: "Earlier finished answer.",
      streaming: true,
      isLastMessage: false,
    }),
    true,
  );
  assert.equal(
    shouldShowAssistantCopy({
      role: "assistant",
      content: "Finished answer [p. 1].",
      streaming: false,
      isLastMessage: true,
    }),
    true,
  );
});

test("markdown copy keeps the source, including citation markers", () => {
  assert.equal(markdownForCopy("See the encoder [p. 1].\n\n"), "See the encoder [p. 1].");
});

test("short responses pad to a landscape or square ratio", () => {
  const layout = chooseCopyImageLayout({ contentHeight: 80 });
  assert.equal(layout.canvasWidth, COPY_IMAGE_WIDTH + COPY_IMAGE_PADDING * 2);
  assert.equal(layout.scale, 1);
  assert.equal(layout.padded, true);
  assert.ok(["16:9", "4:3", "1:1"].includes(layout.ratio));
  const expected = Math.round((layout.canvasWidth * 9) / 16);
  if (layout.ratio === "16:9") assert.equal(layout.canvasHeight, expected);
});

test("medium responses snap to a portrait ratio without scaling", () => {
  const layout = chooseCopyImageLayout({ contentHeight: 800 });
  assert.equal(layout.scale, 1);
  assert.ok(["4:5", "3:4", "9:16"].includes(layout.ratio));
  assert.ok(layout.canvasHeight >= 800 + COPY_IMAGE_PADDING * 2);
});

test("wide tables use the wider capture width", () => {
  const layout = chooseCopyImageLayout({ contentHeight: 200, wide: true });
  assert.equal(layout.contentWidth, COPY_IMAGE_WIDE);
  assert.equal(layout.canvasWidth, COPY_IMAGE_WIDE + COPY_IMAGE_PADDING * 2);
});

test("long responses scale into 9:16 when the text stays readable", () => {
  const canvasWidth = COPY_IMAGE_WIDTH + COPY_IMAGE_PADDING * 2;
  const cap = Math.round((canvasWidth * 16) / 9);
  const contentHeight = cap; // taller than 9:16 after padding, but not extremely tall
  const layout = chooseCopyImageLayout({ contentHeight });
  assert.equal(layout.ratio, "9:16");
  assert.equal(layout.scaled, true);
  assert.ok(layout.scale < 1);
  assert.ok(layout.scale >= COPY_IMAGE_MIN_SCALE);
  assert.equal(layout.canvasHeight, cap);
});

test("very long responses keep a readable scale and cap the canvas height", () => {
  const layout = chooseCopyImageLayout({ contentHeight: 9000 });
  assert.equal(layout.ratio, "tall");
  assert.equal(layout.scaled, true);
  assert.ok(layout.canvasHeight <= COPY_IMAGE_MAX_HEIGHT);
  assert.equal(layout.scale, COPY_IMAGE_MIN_SCALE);
});

test("answers taller than the readable canvas split into page-sized images", () => {
  const tooTall = Math.ceil(COPY_IMAGE_MAX_HEIGHT / COPY_IMAGE_MIN_SCALE) + 80;
  const breaks = [];
  for (let top = 0; top < tooTall; top += 28) {
    breaks.push({ top, bottom: Math.min(tooTall, top + 22) });
  }
  const pages = planCopyImagePages({ contentHeight: tooTall, breaks });
  assert.ok(pages.length > 1);
  for (const page of pages) {
    assert.ok(page.scale >= COPY_IMAGE_MIN_SCALE);
    assert.ok(page.canvasHeight <= COPY_IMAGE_MAX_HEIGHT);
    assert.equal(copyImageExceedsSafeCanvas(page), false);
  }
  assert.equal(pages[0]?.offsetY, 0);
  assert.ok((pages[1]?.offsetY ?? 0) > 0);
});

test("page breaks snap to line boxes and never split a line", () => {
  const breaks = [];
  for (let top = 0; top < 420; top += 28) {
    breaks.push({ top, bottom: top + 22 });
  }
  const pages = planPageRanges(breaks, 420, 90);
  assert.ok(pages.length > 1);
  assert.equal(lineCrossesPageBoundary(breaks, pages), false);
  assert.equal(pages[0]?.offsetY, 0);
  assert.equal(pages[pages.length - 1]?.endY, 420);
  for (let i = 1; i < pages.length; i += 1) {
    assert.equal(pages[i]?.offsetY, pages[i - 1]?.endY);
  }
  for (const page of pages) {
    for (const box of breaks) {
      const overlaps = box.top < page.endY && box.bottom > page.offsetY;
      if (overlaps) {
        assert.ok(box.top >= page.offsetY - 0.5);
        assert.ok(box.bottom <= page.endY + 0.5);
      }
    }
  }
});

test("KaTeX and citation fragments on one visual line group into a single break box", () => {
  const recorded = [
    { top: 330, bottom: 352 },
    { top: 327.5, bottom: 349.3 },
    { top: 332, bottom: 354 },
    { top: 360, bottom: 382 },
    { top: 358.2, bottom: 379.8 },
  ];
  const lines = groupRectsIntoLines(recorded);
  assert.equal(lines.length, 2);
  assert.ok(lines[0]!.top <= 327.5);
  assert.ok(lines[0]!.bottom >= 354);
  assert.ok(lines[1]!.top <= 358.2);
  assert.ok(lines[1]!.bottom >= 382);
  const pages = planPageRanges(lines, 390, 40);
  assert.equal(lineCrossesPageBoundary(lines, pages), false);
  assert.equal(pages.length, 2);
});

test("an oversized unbreakable block is rejected instead of dropping content", () => {
  assert.throws(
    () => planPageRanges([{ top: 0, bottom: 400 }], 400, 120),
    /cannot fit on one image page/,
  );
});

test("a tall code block can split between its internal lines", () => {
  const lines = [];
  for (let top = 0; top < 360; top += 18) {
    lines.push({ top, bottom: top + 16 });
  }
  const pages = planPageRanges(lines, 360, 120);
  assert.ok(pages.length > 1);
  assert.equal(lineCrossesPageBoundary(lines, pages), false);
  assert.equal(pages[pages.length - 1]?.endY, 360);
});

test("clipboard permission errors map to a clear message", () => {
  const denied = new DOMException("Write permission denied.", "NotAllowedError");
  assert.equal(
    clipboardFailureMessage(denied, "Could not copy."),
    "Clipboard permission was denied. Allow clipboard access and try again.",
  );
});

test("plain text keeps citation labels and drops hidden KaTeX mathml", () => {
  const root = withDom(`
    <div class="answer">
      <p>Attention is <span class="katex"><span class="katex-mathml"><math><annotation>QK^T</annotation></math></span><span class="katex-html">QKT</span></span> scaled.</p>
      <p>See <button type="button" class="cite">p. 1</button> and <button type="button" class="cite">p. 2</button>.</p>
    </div>
  `);
  const text = answerPlainText(root);
  assert.match(text, /p\. 1/);
  assert.match(text, /p\. 2/);
  assert.match(text, /QKT/);
  assert.equal(text.includes("QK^T"), false);
});

test("touch layouts prefer a share or preview fallback for image copy", () => {
  assert.equal(
    prefersTouchImageFallback({
      matchMedia: (query: string) => ({ matches: query.includes("pointer: coarse") }) as MediaQueryList,
    }),
    true,
  );
  assert.equal(
    prefersTouchImageFallback({
      matchMedia: (query: string) => ({ matches: query.includes("max-width: 767px") }) as MediaQueryList,
    }),
    true,
  );
  assert.equal(
    prefersTouchImageFallback({
      matchMedia: () => ({ matches: false }) as MediaQueryList,
    }),
    false,
  );
});

test("image copy feedback explains mobile share, download, and preview fallbacks", () => {
  assert.equal(imageCopyFeedback("copied").message, "Copied image");
  assert.match(imageCopyFeedback("shared").message, /share sheet/);
  assert.match(imageCopyFeedback("downloaded").message, /Download PNG/);
  assert.match(imageCopyFeedback("split").message, /too long/);
  assert.match(imageCopyFeedback("preview").message, /Long-press/);
});

test("PNG share files keep the image mime type", () => {
  const file = pngFileFromBlob(new Blob(["png"], { type: "image/png" }));
  assert.equal(file.name, "paperloom-response.png");
  assert.equal(file.type, "image/png");
  assert.equal(typeof canSharePngFile(file), "boolean");
});

test("rich HTML keeps tables, citations, and safe links", () => {
  const root = withDom(`
    <div class="answer">
      <p>Compare the heads <button type="button" class="cite" data-page="3">p. 3</button>.</p>
      <table><thead><tr><th>Head</th><th>Dim</th></tr></thead><tbody><tr><td>1</td><td>64</td></tr></tbody></table>
      <p><a href="https://arxiv.org/abs/1706.03762">paper</a> <a href="javascript:alert(1)">bad</a></p>
      <script>alert(1)</script>
      <iframe src="https://evil.example"></iframe>
    </div>
  `);
  const html = serializeAnswerHtml(root);
  assert.match(html, /<table/);
  assert.match(html, /<th[^>]*>Head<\/th>/);
  assert.match(html, /class="cite"/);
  assert.match(html, />p\. 3</);
  assert.match(html, /href="https:\/\/arxiv.org\/abs\/1706.03762"/);
  assert.equal(html.includes("javascript:"), false);
  assert.equal(html.includes("<script"), false);
  assert.equal(html.includes("<iframe"), false);
  assert.equal(html.includes("<button"), false);
  assert.match(clipboardHtmlDocument(html), /StartFragment/);
});
