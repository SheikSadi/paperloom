import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { CopyResponseActions } from "./CopyResponseActions";

test("copy actions expose three labeled buttons for a completed response", () => {
  const html = renderToStaticMarkup(
    <CopyResponseActions markdown="Hello [p. 1]" getAnswerElement={() => null} />,
  );
  assert.match(html, /aria-label="Copy this response"/);
  assert.match(html, />Copy as MD</);
  assert.match(html, />Rendered image</);
  assert.match(html, />Copy as rich text</);
  assert.match(html, /aria-label="Copy as MD"/);
  assert.match(html, /aria-label="Rendered image"/);
  assert.match(html, /aria-label="Copy as rich text"/);
  assert.match(html, /title="Copy the Markdown source"/);
  assert.match(html, /title="Copy a PNG of the rendered response"/);
  assert.match(html, /title="Copy formatted text for documents"/);
  assert.match(html, /aria-live="polite"/);
  assert.equal(/\sdisabled=/.test(html), false);
  assert.match(html, /aria-disabled="false"/);
});
