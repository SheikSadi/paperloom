import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { BuyCreditsModal } from "./BuyCreditsModal";

test("closed buy-credits modal renders nothing", () => {
  const html = renderToStaticMarkup(<BuyCreditsModal open={false} onClose={() => undefined} />);
  assert.equal(html, "");
});

test("open buy-credits modal exposes a dialog and payment rails", () => {
  const html = renderToStaticMarkup(<BuyCreditsModal open onClose={() => undefined} />);
  assert.match(html, /role="dialog"/);
  assert.match(html, /aria-modal="true"/);
  assert.match(html, /Buy more credits/);
  assert.match(html, /International \(Card \/ Apple Pay\)/);
  assert.match(html, /Bangladesh \(bKash \/ Nagad\)/);
  assert.match(html, /Paid credit balance/);
  assert.match(html, /Free managed spend/);
});
