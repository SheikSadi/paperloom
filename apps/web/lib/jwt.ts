import { createHmac, timingSafeEqual } from "node:crypto";

export const ISSUER = "paperloom-web";
export const API_AUDIENCE = "paperloom-api";
export const SESSION_AUDIENCE = "paperloom-session";

function b64url(data: Buffer | string): string {
  const buffer = typeof data === "string" ? Buffer.from(data) : data;
  return buffer.toString("base64url");
}

function sorted(payload: Record<string, string | number>): Record<string, string | number> {
  return Object.fromEntries(Object.keys(payload).sort().map((key) => [key, payload[key]]));
}

export function signJwt(secret: string, payload: Record<string, string | number>): string {
  if (!secret) throw new Error("INTERNAL_AUTH_SECRET is not configured.");
  const header = b64url(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const body = b64url(JSON.stringify(sorted(payload)));
  const signing = `${header}.${body}`;
  const signature = createHmac("sha256", secret).update(signing).digest();
  return `${signing}.${b64url(signature)}`;
}

export function verifyJwt(secret: string, token: string): Record<string, unknown> {
  if (!secret) throw new Error("INTERNAL_AUTH_SECRET is not configured.");
  const parts = token.split(".");
  if (parts.length !== 3 || parts.some((part) => part.length === 0)) {
    throw new Error("bad token");
  }
  const expected = createHmac("sha256", secret).update(`${parts[0]}.${parts[1]}`).digest();
  const presented = Buffer.from(parts[2], "base64url");
  if (presented.length !== expected.length || !timingSafeEqual(presented, expected)) {
    throw new Error("bad token");
  }
  const header = JSON.parse(Buffer.from(parts[0], "base64url").toString("utf8")) as { alg?: string };
  if (header.alg !== "HS256") throw new Error("bad token");
  const payload = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8")) as Record<string, unknown>;
  return payload;
}

export function signUserToken(
  secret: string,
  uid: string,
  email: string,
  now = Math.floor(Date.now() / 1000),
): string {
  return signJwt(secret, {
    aud: API_AUDIENCE,
    email,
    exp: now + 300,
    iat: now,
    iss: ISSUER,
    sub: uid,
  });
}
