import assert from "node:assert/strict";
import test from "node:test";
import { deskStorage, isHostedDesk, settingsModeReady } from "./settings-mode";

test("hosted session storage wins before settings hydrate", () => {
  assert.equal(deskStorage("gcp", null), "gcp");
  assert.equal(isHostedDesk(deskStorage("gcp", undefined)), true);
  assert.equal(isHostedDesk(deskStorage("local", null)), false);
  assert.equal(settingsModeReady(null, null), false);
  assert.equal(settingsModeReady({ storage: "gcp" }, { mode: "free" }), true);
});
