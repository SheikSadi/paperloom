import assert from "node:assert/strict";
import test from "node:test";
import { prepareAssistantMarkdown } from "./prepare-markdown";

test("rewrites TeX delimiters and single-line display math", () => {
  const prepared = prepareAssistantMarkdown("Let \\(a+b\\) and \\[c+d\\] and\n$$e=f$$");
  assert.match(prepared, /\$a\+b\$/);
  assert.match(prepared, /\$\$\nc\+d\n\$\$/);
  assert.match(prepared, /\$\$\ne=f\n\$\$/);
});

test("leaves math delimiters inside code untouched", () => {
  const source = "Use `\\(a+b\\)` and\n```\n\\[c+d\\]\n$$e=f$$\n```";
  assert.equal(prepareAssistantMarkdown(source), source);
});

test("escapes currency dollars and keeps single-dollar math", () => {
  assert.equal(prepareAssistantMarkdown("Costs $5 and $10 per paper."), "Costs \\$5 and \\$10 per paper.");
  assert.equal(prepareAssistantMarkdown("$0.75/$3.75"), "\\$0.75/\\$3.75");
  assert.equal(prepareAssistantMarkdown("Input $3, output $15."), "Input \\$3, output \\$15.");
  assert.equal(prepareAssistantMarkdown("$1,200"), "\\$1,200");
  assert.equal(prepareAssistantMarkdown("$M \\geq 2$"), "$M \\geq 2$");
  assert.equal(prepareAssistantMarkdown("$2^n$"), "$2^n$");
  assert.equal(prepareAssistantMarkdown("$\\rho = 1$"), "$\\rho = 1$");
  assert.equal(prepareAssistantMarkdown("$0 \\leq x \\leq 1$"), "$0 \\leq x \\leq 1$");
  assert.match(prepareAssistantMarkdown("\\(a+b\\)"), /\$a\+b\$/);
  assert.match(prepareAssistantMarkdown("$$e=f$$"), /\$\$\ne=f\n\$\$/);
});

test("leaves currency and TeX delimiters inside tilde and indented code", () => {
  const tilde = "~~~\nCosts $5 and $10\n\\(a+b\\)\n~~~";
  assert.equal(prepareAssistantMarkdown(tilde), tilde);
  const indented = "Example:\n\n    Costs $5 and $10\n    \\[c+d\\]";
  assert.equal(prepareAssistantMarkdown(indented), indented);
});

test("keeps digit-leading closed math and still escapes currency", () => {
  assert.equal(prepareAssistantMarkdown("$2 + 3$"), "$2 + 3$");
  assert.equal(prepareAssistantMarkdown("$4/2$"), "$4/2$");
  assert.equal(prepareAssistantMarkdown("$100$ and $3.14$"), "$100$ and $3.14$");
  assert.equal(prepareAssistantMarkdown("Costs $5 and $10 per paper."), "Costs \\$5 and \\$10 per paper.");
  assert.equal(prepareAssistantMarkdown("$0.75/$3.75"), "\\$0.75/\\$3.75");
  assert.equal(prepareAssistantMarkdown("Input $3, output $15."), "Input \\$3, output \\$15.");
});

test("rewrites math and currency inside nested lists and list continuations", () => {
  const nested = "- item one\n    - subitem \\(a+b\\) and $5 and $10";
  const nestedPrepared = prepareAssistantMarkdown(nested);
  assert.match(nestedPrepared, /\$a\+b\$/);
  assert.match(nestedPrepared, /\\\$5 and \\\$10/);
  assert.equal(nestedPrepared.includes("\\(a+b\\)"), false);

  const continuation = "- item one\n    \\(a+b\\) costs $5 and $10";
  const continued = prepareAssistantMarkdown(continuation);
  assert.match(continued, /\$a\+b\$/);
  assert.match(continued, /\\\$5 and \\\$10/);
});
