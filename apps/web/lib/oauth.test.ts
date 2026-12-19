import assert from "node:assert/strict";
import test from "node:test";
import { NextRequest } from "next/server";
import { authErrorMessage, deskFlags } from "./auth-ui";
import { authErrorRedirect, logOAuthFailure } from "./oauth";
import { OAUTH_COOKIE, googleClientId, googleClientSecret, inspectOAuthState, internalAuthSecret, signOAuthState } from "./session";
import { signUserToken } from "./jwt";

const ENV_KEYS = [
  "STORAGE",
  "GOOGLE_CLIENT_ID",
  "GOOGLE_CLIENT_SECRET",
  "INTERNAL_AUTH_SECRET",
  "AUTH_URL",
  "AUTH_ORIGIN",
] as const;

function snapshotEnv(): Record<(typeof ENV_KEYS)[number], string | undefined> {
  return Object.fromEntries(ENV_KEYS.map((key) => [key, process.env[key]])) as Record<
    (typeof ENV_KEYS)[number],
    string | undefined
  >;
}

function restoreEnv(previous: Record<(typeof ENV_KEYS)[number], string | undefined>): void {
  for (const key of ENV_KEYS) {
    if (previous[key] === undefined) delete process.env[key];
    else process.env[key] = previous[key];
  }
}

function hostedEnv(): void {
  process.env.STORAGE = "gcp";
  process.env.GOOGLE_CLIENT_ID = "client-id.apps.googleusercontent.com\n";
  process.env.GOOGLE_CLIENT_SECRET = "client-secret\n";
  process.env.INTERNAL_AUTH_SECRET = "test-secret\n";
  process.env.AUTH_URL = "https://research.ai4pbd.com\n";
  delete process.env.AUTH_ORIGIN;
}

function captureLogs(): { lines: string[]; restore: () => void } {
  const lines: string[] = [];
  const original = console.error;
  console.error = (...args: unknown[]) => {
    lines.push(args.map(String).join(" "));
  };
  return {
    lines,
    restore: () => {
      console.error = original;
    },
  };
}

function oauthCookie(state: string, verifier = "pkce-verifier"): string {
  return signOAuthState({ state, verifier, next: "/" });
}

function callbackRequest(query: string, cookie?: string): NextRequest {
  return new NextRequest(`https://research.ai4pbd.com/api/auth/google/callback${query}`, {
    headers: cookie ? { cookie: `${OAUTH_COOKIE}=${cookie}` } : undefined,
  });
}

function assertSafeFailure(location: string | null, logs: string[], secrets: string[]): void {
  assert.ok(location);
  for (const secret of secrets) {
    assert.equal(location.includes(secret), false);
    for (const line of logs) assert.equal(line.includes(secret), false);
  }
}

test("google client helpers trim Secret Manager newlines", () => {
  const previous = snapshotEnv();
  hostedEnv();
  try {
    assert.equal(googleClientId(), "client-id.apps.googleusercontent.com");
    assert.equal(googleClientSecret(), "client-secret");
  } finally {
    restoreEnv(previous);
  }
});

test("oauth start uses a trimmed Google client id", async () => {
  const previous = snapshotEnv();
  hostedEnv();
  try {
    const start = await import("../app/api/auth/google/start/route");
    const response = await start.GET(new NextRequest("https://research.ai4pbd.com/api/auth/google/start?next=/"));
    assert.equal(response.status, 307);
    const location = response.headers.get("location") || "";
    const url = new URL(location);
    assert.equal(url.searchParams.get("client_id"), "client-id.apps.googleusercontent.com");
    assert.equal(url.searchParams.get("redirect_uri"), "https://research.ai4pbd.com/api/auth/google/callback");
    assert.equal(location.includes("\n"), false);
  } finally {
    restoreEnv(previous);
  }
});

test("inspectOAuthState distinguishes a missing cookie from a state mismatch", () => {
  const previous = snapshotEnv();
  hostedEnv();
  try {
    assert.deepEqual(inspectOAuthState(undefined, "abc"), { ok: false, stage: "missing_oauth_cookie" });
    const token = oauthCookie("expected-state");
    assert.deepEqual(inspectOAuthState(token, "other-state"), { ok: false, stage: "state_mismatch" });
    const ok = inspectOAuthState(token, "expected-state");
    assert.equal(ok.ok, true);
  } finally {
    restoreEnv(previous);
  }
});

test("callback logs missing_oauth_cookie and redirects with state_mismatch", async () => {
  const previous = snapshotEnv();
  hostedEnv();
  const logs = captureLogs();
  try {
    const callback = await import("../app/api/auth/google/callback/route");
    const response = await callback.GET(callbackRequest("?code=auth-code-value&state=expected-state"));
    assert.equal(response.status, 307);
    assert.equal(response.headers.get("location"), "https://research.ai4pbd.com/?auth=error&reason=state_mismatch");
    assert.equal(logs.lines.length, 1);
    assert.match(logs.lines[0], /"stage":"missing_oauth_cookie"/);
    assertSafeFailure(response.headers.get("location"), logs.lines, ["auth-code-value", "client-secret", "test-secret"]);
  } finally {
    logs.restore();
    restoreEnv(previous);
  }
});

test("callback logs state_mismatch and redirects with state_mismatch", async () => {
  const previous = snapshotEnv();
  hostedEnv();
  const logs = captureLogs();
  try {
    const callback = await import("../app/api/auth/google/callback/route");
    const response = await callback.GET(
      callbackRequest("?code=auth-code-value&state=wrong-state", oauthCookie("expected-state")),
    );
    assert.equal(response.headers.get("location"), "https://research.ai4pbd.com/?auth=error&reason=state_mismatch");
    assert.match(logs.lines[0], /"stage":"state_mismatch"/);
    assertSafeFailure(response.headers.get("location"), logs.lines, ["auth-code-value", "pkce-verifier"]);
  } finally {
    logs.restore();
    restoreEnv(previous);
  }
});

test("callback handles Google access_denied before token exchange", async () => {
  const previous = snapshotEnv();
  hostedEnv();
  const logs = captureLogs();
  const originalFetch = globalThis.fetch;
  let fetched = false;
  globalThis.fetch = (async () => {
    fetched = true;
    throw new Error("token exchange must not run");
  }) as typeof fetch;
  try {
    const callback = await import("../app/api/auth/google/callback/route");
    const response = await callback.GET(
      callbackRequest("?error=access_denied&error_description=The%20user%20denied%20access&state=expected-state"),
    );
    assert.equal(fetched, false);
    assert.equal(response.headers.get("location"), "https://research.ai4pbd.com/?auth=error&reason=access_denied");
    assert.match(logs.lines[0], /"stage":"oauth_provider_error"/);
    assert.match(logs.lines[0], /"error":"access_denied"/);
    assert.equal(logs.lines[0].includes("error_description"), false);
    assert.equal(logs.lines[0].includes("The user denied access"), false);
  } finally {
    globalThis.fetch = originalFetch;
    logs.restore();
    restoreEnv(previous);
  }
});

test("callback logs token_exchange_failed with Google error fields and trimmed secrets", async () => {
  const previous = snapshotEnv();
  hostedEnv();
  const logs = captureLogs();
  const originalFetch = globalThis.fetch;
  let posted = "";
  globalThis.fetch = (async (_input, init) => {
    posted = String(init?.body || "");
    return new Response(JSON.stringify({ error: "invalid_grant", error_description: "Bad Request" }), {
      status: 400,
      headers: { "content-type": "application/json" },
    });
  }) as typeof fetch;
  try {
    const callback = await import("../app/api/auth/google/callback/route");
    const response = await callback.GET(
      callbackRequest("?code=auth-code-value&state=expected-state", oauthCookie("expected-state")),
    );
    const body = new URLSearchParams(posted);
    assert.equal(body.get("client_id"), "client-id.apps.googleusercontent.com");
    assert.equal(body.get("client_secret"), "client-secret");
    assert.equal(body.get("code"), "auth-code-value");
    assert.equal(response.headers.get("location"), "https://research.ai4pbd.com/?auth=error&reason=token_exchange");
    assert.match(logs.lines[0], /"stage":"token_exchange_failed"/);
    assert.match(logs.lines[0], /"status":400/);
    assert.match(logs.lines[0], /"error":"invalid_grant"/);
    assert.equal(logs.lines[0].includes("error_description"), false);
    assert.equal(logs.lines[0].includes("Bad Request"), false);
    assertSafeFailure(response.headers.get("location"), logs.lines, [
      "auth-code-value",
      "client-secret",
      "pkce-verifier",
      "test-secret",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
    logs.restore();
    restoreEnv(previous);
  }
});

test("callback logs userinfo_failed and profile_not_allowed", async () => {
  const previous = snapshotEnv();
  hostedEnv();
  const logs = captureLogs();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input) => {
    const url = String(input);
    if (url.includes("/token")) {
      return new Response(JSON.stringify({ access_token: "ya29.access-token-value" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    return new Response(JSON.stringify({ error: "invalid_token", error_description: "Invalid Credentials" }), {
      status: 401,
      headers: { "content-type": "application/json" },
    });
  }) as typeof fetch;
  try {
    const callback = await import("../app/api/auth/google/callback/route");
    const failed = await callback.GET(
      callbackRequest("?code=auth-code-value&state=expected-state", oauthCookie("expected-state")),
    );
    assert.equal(failed.headers.get("location"), "https://research.ai4pbd.com/?auth=error&reason=profile_rejected");
    assert.match(logs.lines[0], /"stage":"userinfo_failed"/);
    assert.match(logs.lines[0], /"status":401/);
    assertSafeFailure(failed.headers.get("location"), logs.lines, ["ya29.access-token-value", "auth-code-value"]);

    logs.lines.length = 0;
    globalThis.fetch = (async (input) => {
      const url = String(input);
      if (url.includes("/token")) {
        return new Response(JSON.stringify({ access_token: "ya29.access-token-value" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ sub: "1042", email: "ada@example.com", email_verified: false }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }) as typeof fetch;
    const rejected = await callback.GET(
      callbackRequest("?code=auth-code-value&state=expected-state", oauthCookie("expected-state")),
    );
    assert.equal(rejected.headers.get("location"), "https://research.ai4pbd.com/?auth=error&reason=profile_rejected");
    assert.match(logs.lines[0], /"stage":"profile_not_allowed"/);
    assertSafeFailure(rejected.headers.get("location"), logs.lines, ["ya29.access-token-value", "ada@example.com"]);
  } finally {
    globalThis.fetch = originalFetch;
    logs.restore();
    restoreEnv(previous);
  }
});

test("callback logs network_error without leaking the thrown message", async () => {
  const previous = snapshotEnv();
  hostedEnv();
  const logs = captureLogs();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () => {
    throw new Error("connect failed for code=auth-code-value");
  }) as typeof fetch;
  try {
    const callback = await import("../app/api/auth/google/callback/route");
    const response = await callback.GET(
      callbackRequest("?code=auth-code-value&state=expected-state", oauthCookie("expected-state")),
    );
    assert.equal(response.headers.get("location"), "https://research.ai4pbd.com/?auth=error&reason=token_exchange");
    assert.match(logs.lines[0], /"stage":"network_error"/);
    assertSafeFailure(response.headers.get("location"), logs.lines, ["auth-code-value", "connect failed"]);
  } finally {
    globalThis.fetch = originalFetch;
    logs.restore();
    restoreEnv(previous);
  }
});

test("callback redirects missing_code when state is valid but Google omitted the code", async () => {
  const previous = snapshotEnv();
  hostedEnv();
  const logs = captureLogs();
  try {
    const callback = await import("../app/api/auth/google/callback/route");
    const response = await callback.GET(callbackRequest("?state=expected-state", oauthCookie("expected-state")));
    assert.equal(response.headers.get("location"), "https://research.ai4pbd.com/?auth=error&reason=missing_code");
    assert.match(logs.lines[0], /"stage":"oauth_provider_error"/);
  } finally {
    logs.restore();
    restoreEnv(previous);
  }
});

test("padded INTERNAL_AUTH_SECRET still matches the API verifier vector", () => {
  const previous = process.env.INTERNAL_AUTH_SECRET;
  process.env.INTERNAL_AUTH_SECRET = "test-secret\n";
  try {
    assert.equal(internalAuthSecret(), "test-secret");
    assert.equal(signUserToken(internalAuthSecret(), "1042", "ada@example.com", 1893455700), "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJhdWQiOiJwYXBlcmxvb20tYXBpIiwiZW1haWwiOiJhZGFAZXhhbXBsZS5jb20iLCJleHAiOjE4OTM0NTYwMDAsImlhdCI6MTg5MzQ1NTcwMCwiaXNzIjoicGFwZXJsb29tLXdlYiIsInN1YiI6IjEwNDIifQ.1tEBiaecs6fTAp9KqA318SfOW61RmB7FRgmUan1E2c4");
  } finally {
    if (previous === undefined) delete process.env.INTERNAL_AUTH_SECRET;
    else process.env.INTERNAL_AUTH_SECRET = previous;
  }
});

test("callback succeeds with trimmed secrets and a verified Google profile", async () => {
  const previous = snapshotEnv();
  hostedEnv();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input) => {
    const url = String(input);
    if (url.includes("/token")) {
      return new Response(JSON.stringify({ access_token: "ya29.access-token-value" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    return new Response(
      JSON.stringify({ sub: "1042", email: "ada@example.com", name: "Ada", email_verified: true }),
      { status: 200, headers: { "content-type": "application/json" } },
    );
  }) as typeof fetch;
  try {
    const callback = await import("../app/api/auth/google/callback/route");
    const response = await callback.GET(
      callbackRequest("?code=auth-code-value&state=expected-state", oauthCookie("expected-state")),
    );
    assert.equal(response.status, 307);
    assert.equal(response.headers.get("location"), "https://research.ai4pbd.com/");
    assert.match(response.headers.get("set-cookie") || "", /paperloom_session=/);
  } finally {
    globalThis.fetch = originalFetch;
    restoreEnv(previous);
  }
});

test("auth error copy and desk flags stay plain and mode-specific", () => {
  assert.equal(authErrorRedirect("access_denied").endsWith("/?auth=error&reason=access_denied"), true);
  assert.match(authErrorMessage("access_denied"), /cancelled or denied/);
  assert.match(authErrorMessage("state_mismatch"), /expired or did not match/);
  assert.match(authErrorMessage("token_exchange"), /could not finish/);
  assert.match(authErrorMessage("profile_rejected"), /cannot use this hosted desk/);
  assert.match(authErrorMessage("config_error"), /not configured/);
  assert.match(authErrorMessage("missing_code"), /authorization code/);
  assert.deepEqual(deskFlags("gcp", null), { hosted: true, signedOut: true });
  assert.deepEqual(deskFlags("gcp", { uid: "1042" }), { hosted: true, signedOut: false });
  assert.deepEqual(deskFlags("local", null), { hosted: false, signedOut: false });
  const logs = captureLogs();
  try {
    logOAuthFailure({ stage: "token_exchange_failed", status: 400, error: "invalid_grant" });
    assert.equal(logs.lines[0], '{"event":"oauth_callback_failed","stage":"token_exchange_failed","status":400,"error":"invalid_grant"}');
  } finally {
    logs.restore();
  }
});
