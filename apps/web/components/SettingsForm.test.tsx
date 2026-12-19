import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { SessionProvider } from "./SessionProvider";
import { SettingsForm } from "./SettingsForm";

test("hosted settings first paint does not flash local desk copy", () => {
  const html = renderToStaticMarkup(
    <SessionProvider initial={{ storage: "gcp", user: { uid: "u1", email: "a@example.com", name: "Ada" } }}>
      <SettingsForm />
    </SessionProvider>,
  );
  assert.match(html, /Loading this desk/);
  assert.match(html, /Hosted desk/);
  assert.equal(html.includes("This desk stays local"), false);
  assert.equal(html.includes("Billing"), true);
  assert.equal(html.includes(">Off<"), false);
  assert.equal(html.includes("This desk is self-hosted"), false);
});

test("local settings first paint waits before claiming the desk stays local", () => {
  const html = renderToStaticMarkup(
    <SessionProvider initial={{ storage: "local", user: null }}>
      <SettingsForm />
    </SessionProvider>,
  );
  assert.match(html, /Loading this desk/);
  assert.match(html, /Checking this desk/);
  assert.equal(html.includes("This desk stays local"), false);
});
