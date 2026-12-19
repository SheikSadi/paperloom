import assert from "node:assert/strict";
import test from "node:test";
import { NextRequest } from "next/server";
import { resetIdentityCache } from "./gcp-identity";
import { ISSUER, SESSION_AUDIENCE, signJwt, signUserToken, verifyJwt } from "./jwt";
import { apiBaseUrl, authOrigin, googleProfileAllowed, isConfiguredSecret, readOAuthState, readSessionToken, validUid } from "./session";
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
    incoming: new Headers({
      Authorization: "Bearer browser-token",
      Cookie: "paperloom_session=session-secret",
      "X-Paper": "1",
    }),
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
  assert.equal(headers.get("cookie"), null);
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
      Cookie: "paperloom_session=session-secret",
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
  assert.equal(first.get("cookie"), null);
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

test("jwt helpers reject an empty secret", () => {
  assert.throws(() => signJwt("", { aud: "paperloom-api" }), /INTERNAL_AUTH_SECRET/);
  assert.throws(() => verifyJwt("", "a.b.c"), /INTERNAL_AUTH_SECRET/);
  const previous = process.env.INTERNAL_AUTH_SECRET;
  process.env.INTERNAL_AUTH_SECRET = "";
  try {
    assert.equal(readOAuthState("not-a-token", "state"), null);
  } finally {
    if (previous === undefined) delete process.env.INTERNAL_AUTH_SECRET;
    else process.env.INTERNAL_AUTH_SECRET = previous;
  }
});

test("readSessionToken rejects dot uids", () => {
  const previous = process.env.INTERNAL_AUTH_SECRET;
  process.env.INTERNAL_AUTH_SECRET = "test-secret";
  const now = 1_700_000_000;
  try {
    const dotted = signJwt("test-secret", {
      aud: SESSION_AUDIENCE,
      email: "ada@example.com",
      exp: now + 60,
      iat: now,
      iss: ISSUER,
      name: "Ada",
      sub: ".",
    });
    assert.equal(readSessionToken(dotted, now), null);
    const parent = signJwt("test-secret", {
      aud: SESSION_AUDIENCE,
      email: "ada@example.com",
      exp: now + 60,
      iat: now,
      iss: ISSUER,
      name: "Ada",
      sub: "..",
    });
    assert.equal(readSessionToken(parent, now), null);
    const ok = signJwt("test-secret", {
      aud: SESSION_AUDIENCE,
      email: "ada@example.com",
      exp: now + 60,
      iat: now,
      iss: ISSUER,
      name: "Ada",
      sub: "1042",
    });
    assert.equal(readSessionToken(ok, now)?.uid, "1042");
  } finally {
    if (previous === undefined) delete process.env.INTERNAL_AUTH_SECRET;
    else process.env.INTERNAL_AUTH_SECRET = previous;
  }
});

test("dot uids are rejected", () => {
  assert.equal(validUid("."), false);
  assert.equal(validUid(".."), false);
  assert.equal(validUid("1042"), true);
  assert.equal(googleProfileAllowed({ sub: ".", email_verified: true }), false);
  assert.equal(googleProfileAllowed({ sub: "..", email_verified: true }), false);
});

test("google profiles must have a verified email", () => {
  assert.equal(googleProfileAllowed({ sub: "1042", email_verified: true }), true);
  assert.equal(googleProfileAllowed({ sub: "1042", email_verified: false }), false);
  assert.equal(googleProfileAllowed({ sub: "1042" }), false);
  assert.equal(googleProfileAllowed({ sub: "alice/threads", email_verified: true }), false);
});

test("hosted URLs accept the Cloud Run env names", () => {
  const previous = {
    API_URL: process.env.API_URL,
    PAPERLOOM_API_URL: process.env.PAPERLOOM_API_URL,
    AUTH_URL: process.env.AUTH_URL,
    AUTH_ORIGIN: process.env.AUTH_ORIGIN,
    PAPERLOOM_PUBLIC_URL: process.env.PAPERLOOM_PUBLIC_URL,
  };
  delete process.env.API_URL;
  delete process.env.AUTH_URL;
  delete process.env.AUTH_ORIGIN;
  process.env.PAPERLOOM_API_URL = "https://paperloom-api.example.run.app/";
  process.env.PAPERLOOM_PUBLIC_URL = "https://research.ai4pbd.com/";
  assert.equal(apiBaseUrl(), "https://paperloom-api.example.run.app");
  assert.equal(authOrigin(), "https://research.ai4pbd.com");
  process.env.AUTH_ORIGIN = "https://research.ai4pbd.com";
  delete process.env.PAPERLOOM_PUBLIC_URL;
  assert.equal(authOrigin(), "https://research.ai4pbd.com");
  process.env.AUTH_URL = "http://127.0.0.1:3000";
  process.env.API_URL = "http://localhost:8000";
  assert.equal(authOrigin(), "http://127.0.0.1:3000");
  assert.equal(apiBaseUrl(), "http://localhost:8000");
  process.env.AUTH_URL = "https://research.ai4pbd.com/\n";
  process.env.AUTH_ORIGIN = "https://ignored.example/\n";
  assert.equal(authOrigin(), "https://research.ai4pbd.com");
  for (const [key, value] of Object.entries(previous)) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
});

test("isConfiguredSecret rejects empty and replace-me", () => {
  assert.equal(isConfiguredSecret(""), false);
  assert.equal(isConfiguredSecret("   "), false);
  assert.equal(isConfiguredSecret(undefined), false);
  assert.equal(isConfiguredSecret("replace-me"), false);
  assert.equal(isConfiguredSecret("  Replace-Me  "), false);
  assert.equal(isConfiguredSecret("client-id.apps.googleusercontent.com"), true);
});

test("google oauth routes return 503 for the replace-me placeholder", async () => {
  const keys = ["STORAGE", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "INTERNAL_AUTH_SECRET"] as const;
  const previous = Object.fromEntries(keys.map((key) => [key, process.env[key]]));
  process.env.STORAGE = "gcp";
  process.env.GOOGLE_CLIENT_ID = "replace-me";
  process.env.GOOGLE_CLIENT_SECRET = "Replace-Me";
  process.env.INTERNAL_AUTH_SECRET = "real-internal-secret";
  try {
    const start = await import("../app/api/auth/google/start/route");
    const callback = await import("../app/api/auth/google/callback/route");
    const started = await start.GET(new NextRequest("http://localhost/api/auth/google/start"));
    const returned = await callback.GET(new NextRequest("http://localhost/api/auth/google/callback"));
    assert.equal(started.status, 503);
    assert.equal(returned.status, 307);
    assert.match(returned.headers.get("location") || "", /\/\?auth=error&reason=config_error$/);
    process.env.GOOGLE_CLIENT_ID = "client-id";
    process.env.GOOGLE_CLIENT_SECRET = "client-secret";
    process.env.INTERNAL_AUTH_SECRET = "replace-me";
    const missingInternal = await start.GET(new NextRequest("http://localhost/api/auth/google/start"));
    assert.equal(missingInternal.status, 503);
  } finally {
    for (const key of keys) {
      if (previous[key] === undefined) delete process.env[key];
      else process.env[key] = previous[key];
    }
  }
});

test("sign-out redirects with 303", async () => {
  process.env.AUTH_URL = "http://127.0.0.1:3000";
  const { POST } = await import("../app/api/auth/signout/route");
  const response = await POST();
  assert.equal(response.status, 303);
  assert.equal(response.headers.get("location"), "http://127.0.0.1:3000/");
});

function jwtWithExp(exp: number): string {
  const body = Buffer.from(JSON.stringify({ exp })).toString("base64url");
  return `hdr.${body}.sig`;
}
