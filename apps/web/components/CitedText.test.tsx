import assert from "node:assert/strict";
import test from "node:test";
import { JSDOM } from "jsdom";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { CitedText } from "./CitedText";

function htmlFor(text: string, pageCount?: number): string {
  return renderToStaticMarkup(<CitedText text={text} onJump={() => undefined} pageCount={pageCount} />);
}

test("out-of-range citations render as plain text", () => {
  const html = htmlFor("See [p. 2] and [p. 9].", 3);
  assert.match(html, /Jump to page 2/);
  assert.equal(html.includes("Jump to page 9"), false);
  assert.match(html, /\[p\. 9\]/);
});

test("renders markdown headings, bold, lists, and code blocks", () => {
  const html = htmlFor(
    ["#### Method", "", "The **encoder** uses:", "", "- attention", "- residuals", "", "```", "q = xW", "```"].join(
      "\n",
    ),
  );
  assert.match(html, /<h4[^>]*>Method<\/h4>/);
  assert.match(html, /<strong>encoder<\/strong>/);
  assert.match(html, /<ul>/);
  assert.match(html, /<li>attention<\/li>/);
  assert.match(html, /<pre>/);
  assert.match(html, /q = xW/);
  assert.equal(html.includes("**encoder**"), false);
  assert.equal(html.includes("#### Method"), false);
});

test("renders inline and display LaTeX with KaTeX", () => {
  const html = htmlFor("Let $M \\geq 2$ and\n\n$$f_m^\\star \\circ g_m = h$$\n\nplus \\(a+b\\) and \\[c+d\\].");
  assert.match(html, /class="katex"/);
  assert.match(html, /katex-display/);
  assert.equal(html.includes("$M \\geq 2$"), false);
  assert.equal(html.includes("$$f_m"), false);
  assert.equal(html.includes("\\(a+b\\)"), false);
  assert.equal(html.includes("\\[c+d\\]"), false);
});

test("turns single, list, and range citations into chips", () => {
  const html = htmlFor("See [p. 5], (p. 2), [pp. 3-4], [pp. 3–4], [p. 1, p. 2], and [pp. 1, 3, 5].");
  assert.match(html, /<button[^>]*class="cite"[^>]*>p\. 5<\/button>/);
  assert.match(html, /cite-keep/);
  assert.match(html, />p\. 2</);
  assert.match(html, />pp\. 3–4</);
  assert.match(html, />p\. 1</);
  assert.match(html, />p\. 3</);
  assert.equal(html.includes("[p. 5]"), false);
  assert.equal(html.includes("[pp. 3-4]"), false);
  assert.equal(html.includes("[p. 1, p. 2]"), false);
});

test("renders citations inside bold text, headings, and list items", () => {
  const html = htmlFor("#### Notes [p. 8]\n\n**Claim [p. 5]**\n\n- Result on [pp. 3-4]\n- Also (p. 1)");
  assert.match(html, /<h4[^>]*>Notes <button[^>]*>p\. 8<\/button><\/h4>/);
  assert.match(html, /<strong>Claim <button[^>]*>p\. 5<\/button><\/strong>/);
  assert.match(html, /<li>Result on <button[^>]*>pp\. 3–4<\/button><\/li>/);
  assert.match(html, /<li>Also <button[^>]*>p\. 1<\/button><\/li>/);
});

test("does not turn citations inside code or math into chips", () => {
  const html = htmlFor("Use `[p. 5]` and\n\n```\nsee [pp. 3-4]\n```\n\nthen $x_{[p. 5]}$ done [p. 7].");
  assert.match(html, /<code>\[p\. 5\]<\/code>/);
  assert.match(html, /see \[pp\. 3-4\]/);
  assert.match(html, /class="katex"/);
  assert.match(html, /<button[^>]*>p\. 7<\/button>/);
  const chips = html.match(/<button[^>]*class="cite"/g) ?? [];
  assert.equal(chips.length, 1);
});

test("renders currency as prose and keeps single-dollar math", () => {
  for (const text of ["Costs $5 and $10 per paper.", "$0.75/$3.75", "Input $3, output $15."]) {
    const html = htmlFor(text);
    assert.equal(html.includes("katex"), false);
    assert.match(html, /\$\d/);
  }
  assert.match(htmlFor("Costs $5 and $10 per paper."), /Costs \$5 and \$10 per paper/);
  assert.match(htmlFor("$0.75/$3.75"), /\$0\.75\/\$3\.75/);
  assert.match(htmlFor("Input $3, output $15."), /Input \$3, output \$15/);

  for (const text of [
    "$M \\geq 2$",
    "$2^n$",
    "$\\rho = 1$",
    "\\(a+b\\)",
    "$$e=f$$",
    "$2 + 3$",
    "$4/2$",
    "$100$ and $3.14$",
    "$0 \\leq x \\leq 1$",
  ]) {
    const html = htmlFor(text);
    assert.match(html, /class="katex"/);
    assert.equal(html.includes("katex-error"), false);
  }
});

test("renders math and currency inside nested lists", () => {
  const html = htmlFor("- item one\n    - subitem \\(a+b\\) costs $5 and $10");
  assert.match(html, /class="katex"/);
  assert.match(html, /\$5 and \$10/);
  assert.equal(html.includes("\\(a+b\\)"), false);
});

test("does not render remote markdown images", () => {
  const html = htmlFor("![x](https://evil.example/pixel.png)");
  assert.equal(html.includes("<img"), false);
  assert.match(html, /\[image: x\]/);
});

test("does not nest citation buttons inside markdown links", () => {
  const html = htmlFor("See [note [p. 5]](https://arxiv.org/abs/1706.03762).");
  assert.match(html, /<a [^>]*href="https:\/\/arxiv.org\/abs\/1706.03762"/);
  assert.equal(html.includes("<button"), false);
  assert.match(html, /\[p\. 5\]/);
});

test("does not inject raw HTML from assistant markdown", () => {
  const html = htmlFor('Hello <img src=x onerror=alert(1)> and <script>alert(1)</script>');
  assert.equal(html.includes("<img"), false);
  assert.equal(html.includes("<script>"), false);
});

test("incomplete streaming markdown and math render without throwing", () => {
  assert.doesNotThrow(() => htmlFor("The **encoder"));
  assert.doesNotThrow(() => htmlFor("#### "));
  assert.doesNotThrow(() => htmlFor("Let $M \\geq"));
  assert.doesNotThrow(() => htmlFor("$$\nf_m^\\star \\circ"));
  assert.doesNotThrow(() => htmlFor("See [p."));
  const html = htmlFor("See [p.");
  assert.match(html, /See \[p\./);
});

test("citation chips jump the reader to the cited page", async () => {
  const dom = new JSDOM("<!doctype html><html><body><div id='root'></div></body></html>");
  const { window } = dom;
  const globals = globalThis as Record<string, unknown>;
  globals.IS_REACT_ACT_ENVIRONMENT = true;
  globals.window = window;
  globals.document = window.document;
  globals.HTMLElement = window.HTMLElement;
  globals.Node = window.Node;
  globals.MutationObserver = window.MutationObserver;
  globals.getComputedStyle = window.getComputedStyle.bind(window);
  globals.requestAnimationFrame = (callback: FrameRequestCallback) => setTimeout(callback, 0) as unknown as number;
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: window.navigator });

  const jumps: number[] = [];
  const rootEl = window.document.getElementById("root");
  assert.ok(rootEl);
  const root = createRoot(rootEl);
  await act(async () => {
    root.render(
      <CitedText text="Jump [p. 5], [p. 1, p. 2], and [pp. 3-4]." onJump={(page) => jumps.push(page)} />,
    );
  });

  const buttons = [...rootEl.querySelectorAll("button.cite")];
  assert.deepEqual(
    buttons.map((button) => button.textContent),
    ["p. 5", "p. 1", "p. 2", "pp. 3–4"],
  );
  await act(async () => {
    buttons[0]?.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
    buttons[1]?.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
    buttons[2]?.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
    buttons[3]?.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
  });
  assert.deepEqual(jumps, [5, 1, 2, 3]);
  await act(async () => {
    root.unmount();
  });
});
