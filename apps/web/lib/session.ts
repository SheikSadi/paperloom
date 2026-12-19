import { createHash, randomBytes } from "node:crypto";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { API_AUDIENCE, ISSUER, SESSION_AUDIENCE, signJwt, verifyJwt } from "@/lib/jwt";

export const SESSION_COOKIE = "paperloom_session";
export const OAUTH_COOKIE = "paperloom_oauth";

const UID = /^[A-Za-z0-9._-]{1,128}$/;

export type SessionUser = { uid: string; email: string; name: string };

export function isGcp(storage = process.env.STORAGE): boolean {
  return (storage || "local").trim().toLowerCase() === "gcp";
}

export function envValue(value: string | null | undefined): string {
  return (value || "").trim();
}

export function googleClientId(): string {
  return envValue(process.env.GOOGLE_CLIENT_ID);
}

export function googleClientSecret(): string {
  return envValue(process.env.GOOGLE_CLIENT_SECRET);
}

export function internalAuthSecret(): string {
  return envValue(process.env.INTERNAL_AUTH_SECRET);
}

export function isConfiguredSecret(value: string | null | undefined): boolean {
  const text = envValue(value).toLowerCase();
  return text.length > 0 && text !== "replace-me";
}

export function googleOAuthConfigured(): boolean {
  return (
    isConfiguredSecret(googleClientId()) &&
    isConfiguredSecret(googleClientSecret()) &&
    isConfiguredSecret(internalAuthSecret())
  );
}

export function authOrigin(): string {
  return (
    envValue(process.env.AUTH_URL) ||
    envValue(process.env.AUTH_ORIGIN) ||
    envValue(process.env.PAPERLOOM_PUBLIC_URL) ||
    "http://localhost:3000"
  ).replace(/\/$/, "");
}

export function apiBaseUrl(): string {
  return (envValue(process.env.API_URL) || envValue(process.env.PAPERLOOM_API_URL) || "http://localhost:8000").replace(
    /\/$/,
    "",
  );
}

export function safeNext(value: string | null | undefined): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.includes("\\")) return "/";
  return value;
}

export function cookieFlags(maxAge: number): {
  httpOnly: true;
  sameSite: "lax";
  secure: boolean;
  path: string;
  maxAge: number;
} {
  return {
    httpOnly: true,
    sameSite: "lax",
    secure: authOrigin().startsWith("https://"),
    path: "/",
    maxAge,
  };
}

function secret(): string {
  return internalAuthSecret();
}

export function readSessionToken(token: string | undefined, now = Math.floor(Date.now() / 1000)): SessionUser | null {
  if (!token || !secret()) return null;
  try {
    const payload = verifyJwt(secret(), token);
    if (payload.iss !== ISSUER || payload.aud !== SESSION_AUDIENCE) return null;
    if (!validUid(payload.sub)) return null;
    if (typeof payload.exp !== "number" || payload.exp <= now) return null;
    return {
      uid: payload.sub,
      email: typeof payload.email === "string" ? payload.email : "",
      name: typeof payload.name === "string" ? payload.name : "",
    };
  } catch {
    return null;
  }
}

export function signSession(user: SessionUser, now = Math.floor(Date.now() / 1000)): string {
  return signJwt(secret(), {
    aud: SESSION_AUDIENCE,
    email: user.email,
    exp: now + 60 * 60 * 24 * 7,
    iat: now,
    iss: ISSUER,
    name: user.name,
    sub: user.uid,
  });
}

export async function readSession(): Promise<SessionUser | null> {
  if (!isGcp()) return null;
  const jar = await cookies();
  return readSessionToken(jar.get(SESSION_COOKIE)?.value);
}

export async function gateHostedPage(nextPath: string): Promise<void> {
  if (!isGcp()) return;
  const user = await readSession();
  if (!user) redirect(`/api/auth/google/start?next=${encodeURIComponent(safeNext(nextPath))}`);
}

export function signOAuthState(payload: { state: string; verifier: string; next: string }, now = Math.floor(Date.now() / 1000)): string {
  return signJwt(secret(), {
    aud: "paperloom-oauth",
    exp: now + 600,
    iat: now,
    iss: ISSUER,
    next: payload.next,
    state: payload.state,
    sub: "oauth",
    verifier: payload.verifier,
  });
}

export function readOAuthState(token: string | undefined, expectedState: string, now = Math.floor(Date.now() / 1000)): { verifier: string; next: string } | null {
  if (!token || !secret()) return null;
  try {
    const payload = verifyJwt(secret(), token);
    if (payload.iss !== ISSUER || payload.aud !== "paperloom-oauth") return null;
    if (payload.state !== expectedState) return null;
    if (typeof payload.exp !== "number" || payload.exp <= now) return null;
    if (typeof payload.verifier !== "string" || typeof payload.next !== "string") return null;
    return { verifier: payload.verifier, next: safeNext(payload.next) };
  } catch {
    return null;
  }
}

export function inspectOAuthState(
  token: string | undefined,
  expectedState: string,
  now = Math.floor(Date.now() / 1000),
): { ok: true; verifier: string; next: string } | { ok: false; stage: "missing_oauth_cookie" | "state_mismatch" } {
  if (!token) return { ok: false, stage: "missing_oauth_cookie" };
  const parsed = readOAuthState(token, expectedState, now);
  if (!parsed) return { ok: false, stage: "state_mismatch" };
  return { ok: true, ...parsed };
}

export function newPkce(): { verifier: string; challenge: string; state: string } {
  const verifier = randomBytes(32).toString("base64url");
  const challenge = createHash("sha256").update(verifier).digest("base64url");
  const state = randomBytes(24).toString("base64url");
  return { verifier, challenge, state };
}

export function googleAuthUrl(challenge: string, state: string): string {
  const url = new URL("https://accounts.google.com/o/oauth2/v2/auth");
  url.searchParams.set("client_id", googleClientId());
  url.searchParams.set("redirect_uri", `${authOrigin()}/api/auth/google/callback`);
  url.searchParams.set("response_type", "code");
  url.searchParams.set("scope", "openid email profile");
  url.searchParams.set("state", state);
  url.searchParams.set("code_challenge", challenge);
  url.searchParams.set("code_challenge_method", "S256");
  url.searchParams.set("prompt", "select_account");
  return url.toString();
}

export function validUid(value: unknown): value is string {
  return typeof value === "string" && value !== "." && value !== ".." && UID.test(value);
}

export function googleProfileAllowed<T extends { sub?: unknown; email_verified?: unknown }>(
  profile: T,
): profile is T & { sub: string } {
  return validUid(profile.sub) && profile.email_verified === true;
}

export const apiAudience = API_AUDIENCE;
