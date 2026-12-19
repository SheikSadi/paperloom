import assert from "node:assert/strict";
import test from "node:test";
import { resetIdentityCache } from "./gcp-identity";
import { forwardBillingPublic } from "./billing-proxy";

test("slack interact proxy forwards the raw body and Slack signature headers", async () => {
  resetIdentityCache();
  const payload = "payload=%7B%22type%22%3A%22block_actions%22%7D";
  const calls: { url: string; body: string; headers: Headers }[] = [];
  const request = new Request("https://research.ai4pbd.com/api/billing/slack/interact", {
    method: "POST",
    headers: {
      cookie: "paperloom_session=session-secret",
      authorization: "Bearer browser-token",
      "x-slack-signature": "v0=abc",
      "x-slack-request-timestamp": "1700000000",
      "content-type": "application/x-www-form-urlencoded",
    },
    body: payload,
  });
  const response = await forwardBillingPublic({
    request,
    apiUrl: "http://127.0.0.1:9",
    storage: "local",
    path: "/api/billing/slack/interact",
    forwardHeaders: ["x-slack-signature", "x-slack-request-timestamp", "content-type"],
    fetchImpl: async (input, init) => {
      calls.push({
        url: String(input),
        body: Buffer.from(init?.body as ArrayBuffer).toString("utf8"),
        headers: new Headers(init?.headers),
      });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });
  assert.equal(response.status, 200);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://127.0.0.1:9/api/billing/slack/interact");
  assert.equal(calls[0].body, payload);
  assert.equal(calls[0].headers.get("cookie"), null);
  assert.equal(calls[0].headers.get("authorization"), null);
  assert.equal(calls[0].headers.get("x-slack-signature"), "v0=abc");
  assert.equal(calls[0].headers.get("x-slack-request-timestamp"), "1700000000");
  assert.equal(calls[0].headers.get("content-type"), "application/x-www-form-urlencoded");
});

test("top-up confirm proxy forwards GET query and POST form body as HTML", async () => {
  const calls: { url: string; method: string; body: string }[] = [];
  const fetchImpl: typeof fetch = async (input, init) => {
    calls.push({
      url: String(input),
      method: String(init?.method || "GET"),
      body: init?.body ? Buffer.from(init.body as ArrayBuffer).toString("utf8") : "",
    });
    return new Response("<html>ok</html>", {
      status: 200,
      headers: {
        "content-type": "text/html; charset=utf-8",
        "x-frame-options": "DENY",
        "content-security-policy": "frame-ancestors 'none'",
        "referrer-policy": "no-referrer",
        "cache-control": "no-store",
      },
    });
  };
  const getResponse = await forwardBillingPublic({
    request: new Request("https://research.ai4pbd.com/api/billing/topup/confirm?token=abc.def"),
    apiUrl: "http://127.0.0.1:9",
    storage: "local",
    path: "/api/billing/topup/confirm",
    forwardHeaders: ["content-type"],
    fetchImpl,
  });
  assert.equal(getResponse.status, 200);
  assert.match(await getResponse.text(), /ok/);
  assert.equal(getResponse.headers.get("content-type"), "text/html; charset=utf-8");
  assert.equal(getResponse.headers.get("x-frame-options"), "DENY");
  assert.equal(getResponse.headers.get("content-security-policy"), "frame-ancestors 'none'");
  assert.equal(getResponse.headers.get("referrer-policy"), "no-referrer");
  assert.equal(getResponse.headers.get("cache-control"), "no-store");

  const postResponse = await forwardBillingPublic({
    request: new Request("https://research.ai4pbd.com/api/billing/topup/confirm", {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: "token=abc.def",
    }),
    apiUrl: "http://127.0.0.1:9",
    storage: "local",
    path: "/api/billing/topup/confirm",
    forwardHeaders: ["content-type"],
    fetchImpl,
  });
  assert.equal(postResponse.status, 200);
  assert.equal(postResponse.headers.get("x-frame-options"), "DENY");
  assert.equal(postResponse.headers.get("content-security-policy"), "frame-ancestors 'none'");
  assert.equal(postResponse.headers.get("referrer-policy"), "no-referrer");
  assert.equal(postResponse.headers.get("cache-control"), "no-store");
  assert.equal(calls[0].url, "http://127.0.0.1:9/api/billing/topup/confirm?token=abc.def");
  assert.equal(calls[0].method, "GET");
  assert.equal(calls[1].url, "http://127.0.0.1:9/api/billing/topup/confirm");
  assert.equal(calls[1].method, "POST");
  assert.equal(calls[1].body, "token=abc.def");
});
