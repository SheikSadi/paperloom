import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AuthErrorBanner } from "./AuthErrorBanner";
import { HomeDeskChrome } from "./HomeDeskChrome";

test("auth error banner renders a plain-English alert with Try again", () => {
  const html = renderToStaticMarkup(<AuthErrorBanner reason="access_denied" onDismiss={() => undefined} />);
  assert.match(html, /role="alert"/);
  assert.match(html, /Google sign-in was cancelled or denied/);
  assert.match(html, /Try again/);
  assert.match(html, /\/api\/auth\/google\/start\?next=\//);
  assert.match(html, /Dismiss/);
});

test("hosted signed-out first paint shows Hosted desk and a content-sized sign-in button", () => {
  const html = renderToStaticMarkup(
    <HomeDeskChrome hosted signedOut authNotice="token_exchange" onDismissAuthNotice={() => undefined}>
      <section>Recently opened</section>
    </HomeDeskChrome>,
  );
  assert.match(html, /Hosted desk/);
  assert.equal(html.includes("Local desk"), false);
  assert.match(html, /Sign in with Google/);
  assert.match(html, /inline-flex w-fit/);
  assert.match(html, /justify-center/);
  assert.match(html, /Google could not finish signing you in/);
  assert.match(html, /Recently opened/);
});

test("hosted signed-in first paint hides the auth error banner", () => {
  const html = renderToStaticMarkup(
    <HomeDeskChrome hosted signedOut={false} authNotice="access_denied" onDismissAuthNotice={() => undefined}>
      <section>Recently opened</section>
    </HomeDeskChrome>,
  );
  assert.match(html, /Hosted desk/);
  assert.equal(html.includes("role=\"alert\""), false);
  assert.equal(html.includes("Sign in with Google"), false);
  assert.match(html, /Recently opened/);
});

test("local first paint shows Local desk and the paper form chrome", () => {
  const html = renderToStaticMarkup(
    <HomeDeskChrome hosted={false} signedOut={false} authNotice={null} onDismissAuthNotice={() => undefined}>
      <section>Recently opened</section>
    </HomeDeskChrome>,
  );
  assert.match(html, /Local desk/);
  assert.equal(html.includes("Hosted desk"), false);
  assert.equal(html.includes("Sign in with Google"), false);
  assert.equal(html.includes("role=\"alert\""), false);
  assert.match(html, /Recently opened/);
});
