import assert from "node:assert/strict";
import test from "node:test";
import { resetIdentityCache } from "./gcp-identity";
import { forwardPolarWebhook, MAX_WEBHOOK_BYTES, readLimitedBody } from "./polar-webhook";

function jwtWithExp(exp: number): string {
  const body = Buffer.from(JSON.stringify({ exp })).toString("base64url");
  return `hdr.${body}.sig`;
}

test("polar webhook forwards the raw body and strips cookies and browser auth", async () => {
  resetIdentityCache();
  const calls: { url: string; body: string; headers: Headers }[] = [];
  const payload = '{"type":"order.paid","data":{"id":"order_12345678"}}';
  const request = new Request("http://localhost/api/billing/webhooks/polar", {
    method: "POST",
    headers: {
      cookie: "paperloom_session=session-secret",
      authorization: "Bearer browser-token",
      "x-paperloom-user-token": "forged",
      "webhook-id": "msg_12345678",
      "webhook-timestamp": "1700000000",
      "webhook-signature": "v1,abc",
      "content-type": "application/json",
    },
    body: payload,
  });
  const response = await forwardPolarWebhook({
    request,
    apiUrl: "http://127.0.0.1:9",
    storage: "local",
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
  assert.equal(calls[0].url, "http://127.0.0.1:9/api/billing/webhooks/polar");
  assert.equal(calls[0].body, payload);
  assert.equal(calls[0].headers.get("cookie"), null);
  assert.equal(calls[0].headers.get("authorization"), null);
  assert.equal(calls[0].headers.get("x-paperloom-user-token"), null);
  assert.equal(calls[0].headers.get("webhook-id"), "msg_12345678");
  assert.equal(calls[0].headers.get("webhook-timestamp"), "1700000000");
  assert.equal(calls[0].headers.get("webhook-signature"), "v1,abc");
  assert.equal(calls[0].headers.get("content-type"), "application/json");
});

test("hosted polar webhook adds the identity token and still drops the session", async () => {
  resetIdentityCache();
  const now = () => 1_700_000_000_000;
  const identity = jwtWithExp(Math.floor(now() / 1000) + 3600);
  const payload = '{"type":"subscription.active"}';
  let upstreamAuth: string | null = null;
  let upstreamCookie: string | null = null;
  let upstreamUser: string | null = null;
  const request = new Request("https://research.ai4pbd.com/api/billing/webhooks/polar", {
    method: "POST",
    headers: {
      cookie: "paperloom_session=session-secret",
      authorization: "Bearer browser-token",
      "x-paperloom-user-token": "forged",
      "webhook-id": "msg_hosted01",
      "webhook-signature": "v1,sig",
      "content-type": "application/json",
    },
    body: payload,
  });
  await forwardPolarWebhook({
    request,
    apiUrl: "https://paperloom-api.example.run.app",
    storage: "gcp",
    now,
    fetchImpl: async (input, init) => {
      const url = String(input);
      if (url.includes("metadata.google.internal")) {
        return new Response(identity, { status: 200 });
      }
      const headers = new Headers(init?.headers);
      upstreamAuth = headers.get("authorization");
      upstreamCookie = headers.get("cookie");
      upstreamUser = headers.get("x-paperloom-user-token");
      assert.equal(Buffer.from(init?.body as ArrayBuffer).toString("utf8"), payload);
      assert.equal(headers.get("webhook-id"), "msg_hosted01");
      return new Response("{}", { status: 200, headers: { "content-type": "application/json" } });
    },
  });
  assert.equal(upstreamCookie, null);
  assert.equal(upstreamUser, null);
  assert.equal(upstreamAuth, `Bearer ${identity}`);
});

test("polar webhook rejects a body larger than 1 MB before forwarding", async () => {
  let called = false;
  const response = await forwardPolarWebhook({
    request: new Request("http://localhost/api/billing/webhooks/polar", {
      method: "POST",
      headers: { "content-type": "application/json", "webhook-id": "msg_12345678" },
      body: "x".repeat(MAX_WEBHOOK_BYTES + 1),
    }),
    apiUrl: "http://127.0.0.1:9",
    storage: "local",
    fetchImpl: async () => {
      called = true;
      return new Response("{}", { status: 200 });
    },
  });
  assert.equal(called, false);
  assert.equal(response.status, 413);
  const body = (await response.json()) as { detail: string };
  assert.match(body.detail, /too large/);
});

test("content-length over 1 MiB is rejected before the body is read", async () => {
  let cancelled = false;
  let pulled = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      pulled += 1;
      controller.enqueue(new Uint8Array([1]));
      controller.close();
    },
    cancel() {
      cancelled = true;
    },
  });
  const headers = {
    get(name: string) {
      return name.toLowerCase() === "content-length" ? String(MAX_WEBHOOK_BYTES + 1) : null;
    },
  };
  const result = await readLimitedBody(headers, body);
  assert.ok(result instanceof Response);
  assert.equal(result.status, 413);
  assert.equal(cancelled, true);
  assert.equal(pulled, 0);
});

test("a streamed webhook body is cancelled once it passes 1 MiB", async () => {
  let cancelled = false;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      controller.enqueue(new Uint8Array(400_000));
    },
    cancel() {
      cancelled = true;
    },
  });
  const result = await readLimitedBody(new Headers(), body);
  assert.ok(result instanceof Response);
  assert.equal(result.status, 413);
  assert.equal(cancelled, true);
});

test("polar webhook turns an upstream failure into 502", async () => {
  const response = await forwardPolarWebhook({
    request: new Request("http://localhost/api/billing/webhooks/polar", {
      method: "POST",
      headers: { "content-type": "application/json", "webhook-id": "msg_12345678" },
      body: "{}",
    }),
    apiUrl: "http://127.0.0.1:9",
    storage: "local",
    fetchImpl: async () => {
      throw new Error("connection refused");
    },
  });
  assert.equal(response.status, 502);
  const body = (await response.json()) as { detail: string };
  assert.match(body.detail, /billing API/);
});

test("hosted polar webhook turns a metadata failure into 503", async () => {
  resetIdentityCache();
  let upstream = false;
  const response = await forwardPolarWebhook({
    request: new Request("http://localhost/api/billing/webhooks/polar", {
      method: "POST",
      headers: { "content-type": "application/json", "webhook-id": "msg_12345678" },
      body: "{}",
    }),
    apiUrl: "https://paperloom-api.example.run.app",
    storage: "gcp",
    fetchImpl: async (input) => {
      const url = String(input);
      if (url.includes("metadata.google.internal")) {
        throw new Error("metadata down");
      }
      upstream = true;
      return new Response("{}", { status: 200 });
    },
  });
  assert.equal(upstream, false);
  assert.equal(response.status, 503);
  const body = (await response.json()) as { detail: string };
  assert.match(body.detail, /authorize/);
});
