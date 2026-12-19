import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { BuyCreditsModal, bdTopupInstructionText, isHttpsCheckoutUrl } from "./BuyCreditsModal";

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

test("Bangladesh top-up copy tells buyers to use Send Money to a Personal number", () => {
  const text = bdTopupInstructionText(600, "01700000000");
  assert.match(text, /Send Money/);
  assert.match(text, /Personal/);
  assert.match(text, /600 BDT/);
  assert.match(text, /01700000000/);
  assert.equal(text.includes("Merchant Payment"), false);
  assert.equal(
    text,
    "Use Send Money to send 600 BDT to 01700000000 (Personal), then submit your sender number and TrxID.",
  );
});

test("checkout redirects accept only https Polar URLs", () => {
  assert.equal(isHttpsCheckoutUrl("https://buy.polar.sh/checkout/abc"), true);
  assert.equal(isHttpsCheckoutUrl("http://buy.polar.sh/checkout/abc"), false);
  assert.equal(isHttpsCheckoutUrl("javascript:alert(1)"), false);
  assert.equal(isHttpsCheckoutUrl("not a url"), false);
});
