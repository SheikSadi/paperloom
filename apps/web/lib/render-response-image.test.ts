import assert from "node:assert/strict";
import test from "node:test";
import { JSDOM } from "jsdom";
import { lineCrossesPageBoundary, planPageRanges } from "./copy-response";
import { collectBreakBoxes, lineBoxes } from "./render-response-image";

function rect(top: number, bottom: number, left = 0, width = 40): DOMRect {
  return {
    x: left,
    y: top,
    top,
    bottom,
    left,
    right: left + width,
    width,
    height: bottom - top,
    toJSON() {
      return this;
    },
  } as DOMRect;
}

test("line box collection keeps inline math and citation chips on one visual line", () => {
  const dom = new JSDOM(`<!doctype html><div id="root"><p id="line">Scale <span class="katex"><span class="katex-html">d</span></span> beside <span class="cite">p. 4</span> and more text.</p></div>`);
  const root = dom.window.document.getElementById("root") as HTMLElement;
  const line = dom.window.document.getElementById("line") as HTMLElement;
  const katex = line.querySelector(".katex") as HTMLElement;
  const cite = line.querySelector(".cite") as HTMLElement;

  root.getBoundingClientRect = () => rect(0, 80, 0, 720);
  line.getBoundingClientRect = () => rect(10, 48, 0, 720);
  katex.getBoundingClientRect = () => rect(8, 46, 80, 36);
  cite.getBoundingClientRect = () => rect(12, 34, 200, 42);

  dom.window.Range.prototype.getClientRects = function getClientRects() {
    return [
      rect(14, 32, 0, 70),
      rect(6, 28, 80, 12),
      rect(18, 40, 96, 10),
      rect(11, 30, 140, 50),
      rect(16, 36, 200, 42),
      rect(13, 33, 250, 80),
    ] as unknown as DOMRectList;
  };

  const lines = lineBoxes(line, 0);
  assert.equal(lines.length, 1);
  assert.ok(lines[0]!.top <= 6);
  assert.ok(lines[0]!.bottom >= 46);

  const boxes = collectBreakBoxes(root);
  assert.equal(boxes.length, 1);
  const pages = planPageRanges(
    [
      ...boxes,
      { top: 60, bottom: 96 },
    ],
    96,
    50,
  );
  assert.equal(lineCrossesPageBoundary(boxes, pages), false);
  assert.ok(pages[0]!.endY >= 46);
});

test("a code block taller than a page contributes one break box per line", () => {
  const rows = Array.from({ length: 8 }, (_, index) => `row ${index + 1}`).join("\n");
  const dom = new JSDOM(`<!doctype html><div id="root"><pre>${rows}</pre></div>`);
  const root = dom.window.document.getElementById("root") as HTMLElement;
  const pre = root.querySelector("pre") as HTMLElement;
  root.getBoundingClientRect = () => rect(0, 200, 0, 720);
  pre.getBoundingClientRect = () => rect(0, 160, 0, 720);
  dom.window.Range.prototype.getClientRects = function getClientRects() {
    return Array.from({ length: 8 }, (_, index) => rect(index * 20, index * 20 + 16, 0, 200)) as unknown as DOMRectList;
  };

  const boxes = collectBreakBoxes(root, 100);
  assert.equal(boxes.length, 8);
  const pages = planPageRanges(boxes, 160, 100);
  assert.ok(pages.length > 1);
  assert.equal(lineCrossesPageBoundary(boxes, pages), false);
  assert.equal(pages[pages.length - 1]?.endY, 160);
});
