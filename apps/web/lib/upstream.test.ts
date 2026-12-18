import assert from "node:assert/strict";
import test from "node:test";
import { resetIdentityCache } from "./gcp-identity";
import { signUserToken } from "./jwt";
import { UpstreamAuthError, buildUpstreamHeaders } from "./upstream";

const VECTOR =
  "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJhdWQiOiJwYXBlcmxvb20tYXBpIiwiZW1haWwiOiJhZGFAZXhhbXBsZS5jb20iLCJleHAiOjE4OTM0NTYwMDAsImlhdCI6MTg5MzQ1NTcwMCwiaXNzIjoicGFwZXJsb29tLXdlYiIsInN1YiI6IjEwNDIifQ.1tEBiaecs6fTAp9KqA318SfOW61RmB7FRgmUan1E2c4";

test("user token matches the API verifier vector", () => {
  assert.equal(signUserToken("test-secret", "1042", "ada@example.com", 1893455700), VECTOR);
});

test("local mode strips browser authorization and never calls metadata", async () => {
  resetIdentityCache();
  let called = false;
  const headers = await buildUpstreamHeaders({
    storage: "local",
    incoming: new Headers({ Authorization: "Bearer browser-token", "X-Paper": "1" }),
    audience: "https://paperloom-api.example.run.app",
    session: null,
    secret: "",
    fetchImpl: async () => {
      called = true;
      throw new Error("metadata must not be called");
    },
  });
  assert.equal(called, false);
  assert.equal(headers.get("authorization"), null);
  assert.equal(headers.get("x-paperloom-user-token"), null);
  assert.equal(headers.get("x-paper"), "1");
});

test("hosted mode caches the identity token and replaces browser authorization", async () => {
  resetIdentityCache();
  const calls: string[] = [];
  const now = () => 1_700_000_000_000;
  const identity = jwtWithExp(Math.floor(now() / 1000) + 3600);
  const fetchImpl: typeof fetch = async (input, init) => {
    const url = String(input);
    calls.push(url);
    const headers = new Headers(init?.headers);
    assert.equal(headers.get("Metadata-Flavor"), "Google");
    assert.match(
      url,
      /^http:\/\/metadata\.google\.internal\/computeMetadata\/v1\/instance\/service-accounts\/default\/identity\?audience=/,
    );
    assert.match(url, /paperloom-api\.example\.run\.app/);
    return new Response(identity, { status: 200 });
  };
  const first = await buildUpstreamHeaders({
    storage: "gcp",
    incoming: new Headers({
      Authorization: "Bearer browser-token",
      "X-PaperLoom-User-Token": "forged",
    }),
    audience: "https://paperloom-api.example.run.app",
    session: { uid: "1042", email: "ada@example.com" },
    secret: "test-secret",
    fetchImpl,
    now,
  });
  const second = await buildUpstreamHeaders({
    storage: "gcp",
    incoming: new Headers(),
    audience: "https://paperloom-api.example.run.app",
    session: { uid: "1042", email: "ada@example.com" },
    secret: "test-secret",
    fetchImpl,
    now,
  });
  assert.equal(calls.length, 1);
  assert.equal(first.get("authorization"), `Bearer ${identity}`);
  assert.equal(second.get("authorization"), `Bearer ${identity}`);
  assert.equal(first.get("x-paperloom-user-token")?.split(".").length, 3);
  assert.notEqual(first.get("authorization"), "Bearer browser-token");
  assert.notEqual(first.get("x-paperloom-user-token"), "forged");
});

test("hosted mode refuses an anonymous caller before metadata", async () => {
  resetIdentityCache();
  await assert.rejects(
    () =>
      buildUpstreamHeaders({
        storage: "gcp",
        incoming: new Headers({ Authorization: "Bearer browser-token" }),
        audience: "https://paperloom-api.example.run.app",
        session: null,
        secret: "test-secret",
        fetchImpl: async () => {
          throw new Error("metadata must not be called");
        },
      }),
    (error: unknown) => error instanceof UpstreamAuthError && error.status === 401,
  );
});

function jwtWithExp(exp: number): string {
  const body = Buffer.from(JSON.stringify({ exp })).toString("base64url");
  return `hdr.${body}.sig`;
}
