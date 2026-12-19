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
