import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { ManagedCapNotice } from "./ManagedCapNotice";
import { MANAGED_CAP_MESSAGE } from "../lib/managed-cap";

test("cap-reached prompt offers BYOK and a local Ollama path", () => {
  const html = renderToStaticMarkup(<ManagedCapNotice />);
  assert.match(html, /Managed AI credit limit reached/);
  assert.match(html, new RegExp(MANAGED_CAP_MESSAGE.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
  assert.match(html, /href="\/settings#byok"/);
  assert.match(html, /Use your own API key/);
  assert.match(html, /Run PaperLoom locally/);
  assert.match(html, /Buy more credits/);
  assert.match(html, /#run-locally-with-ollama/);
});

test("busy spend asks the reader to retry", () => {
  const html = renderToStaticMarkup(
    <ManagedCapNotice busy message="Managed AI is busy with another request. Retry in a moment." />,
  );
  assert.match(html, /Managed AI is busy/);
  assert.match(html, /Retry in a moment/);
  assert.equal(html.includes("Managed AI credit limit reached"), false);
  assert.equal(html.includes(">Buy more credits<"), false);
});

test("unavailable spend uses a different heading from the cap notice", () => {
  const html = renderToStaticMarkup(<ManagedCapNotice unavailable />);
  assert.match(html, /Managed AI spend unavailable/);
  assert.equal(html.includes("Managed AI credit limit reached"), false);
  assert.equal(html.includes(">Buy more credits<"), false);
});
