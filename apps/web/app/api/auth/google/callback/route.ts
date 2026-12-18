import { NextRequest, NextResponse } from "next/server";
import {
  OAUTH_COOKIE,
  SESSION_COOKIE,
  authOrigin,
  cookieFlags,
  isConfiguredSecret,
  isGcp,
  googleProfileAllowed,
  readOAuthState,
  signSession,
} from "@/lib/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(request: NextRequest): Promise<Response> {
  if (!isGcp()) {
    return NextResponse.json({ detail: "Google sign-in is only used on the hosted desk." }, { status: 404 });
  }
  if (
    !isConfiguredSecret(process.env.GOOGLE_CLIENT_ID) ||
    !isConfiguredSecret(process.env.GOOGLE_CLIENT_SECRET) ||
    !isConfiguredSecret(process.env.INTERNAL_AUTH_SECRET)
  ) {
    return NextResponse.json({ detail: "Google sign-in is not configured." }, { status: 503 });
  }
  const code = request.nextUrl.searchParams.get("code") || "";
  const state = request.nextUrl.searchParams.get("state") || "";
  const oauth = readOAuthState(request.cookies.get(OAUTH_COOKIE)?.value, state);
  const failure = NextResponse.redirect(`${authOrigin()}/?auth=error`);
  failure.cookies.set(OAUTH_COOKIE, "", cookieFlags(0));
  if (!oauth || !code) return failure;

  const body = new URLSearchParams({
    code,
    client_id: process.env.GOOGLE_CLIENT_ID || "",
    client_secret: process.env.GOOGLE_CLIENT_SECRET || "",
    redirect_uri: `${authOrigin()}/api/auth/google/callback`,
    grant_type: "authorization_code",
    code_verifier: oauth.verifier,
  });
  let accessToken = "";
  try {
    const tokenResponse = await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body,
    });
    if (!tokenResponse.ok) return failure;
    const token = (await tokenResponse.json()) as { access_token?: string };
    accessToken = token.access_token || "";
  } catch {
    return failure;
  }
  if (!accessToken) return failure;

  let profile: { sub?: unknown; email?: unknown; name?: unknown; email_verified?: unknown };
  try {
    const profileResponse = await fetch("https://www.googleapis.com/oauth2/v3/userinfo", {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    if (!profileResponse.ok) return failure;
    profile = (await profileResponse.json()) as typeof profile;
  } catch {
    return failure;
  }
  if (!googleProfileAllowed(profile)) return failure;
  const email = typeof profile.email === "string" ? profile.email : "";
  const name = typeof profile.name === "string" ? profile.name : email;
  const response = NextResponse.redirect(`${authOrigin()}${oauth.next}`);
  response.cookies.set(SESSION_COOKIE, signSession({ uid: profile.sub, email, name }), cookieFlags(60 * 60 * 24 * 7));
  response.cookies.set(OAUTH_COOKIE, "", cookieFlags(0));
  return response;
}
