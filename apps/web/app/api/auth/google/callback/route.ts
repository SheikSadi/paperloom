import { NextRequest, NextResponse } from "next/server";
import {
  authErrorRedirect,
  logOAuthFailure,
  reasonForProviderError,
  safeGoogleError,
  type AuthErrorReason,
  type OAuthFailureStage,
} from "@/lib/oauth";
import {
  OAUTH_COOKIE,
  SESSION_COOKIE,
  authOrigin,
  cookieFlags,
  googleClientId,
  googleClientSecret,
  googleOAuthConfigured,
  googleProfileAllowed,
  inspectOAuthState,
  isGcp,
  signSession,
} from "@/lib/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

function fail(
  stage: OAuthFailureStage,
  reason: AuthErrorReason,
  extra?: { status?: number; error?: string },
): NextResponse {
  logOAuthFailure({ stage, ...extra });
  const failure = NextResponse.redirect(authErrorRedirect(reason));
  failure.cookies.set(OAUTH_COOKIE, "", cookieFlags(0));
  return failure;
}

async function googleErrorCode(response: Response): Promise<string | undefined> {
  try {
    const payload = (await response.json()) as { error?: unknown };
    return safeGoogleError(payload.error);
  } catch {
    return undefined;
  }
}

export async function GET(request: NextRequest): Promise<Response> {
  if (!isGcp()) {
    return NextResponse.json({ detail: "Google sign-in is only used on the hosted desk." }, { status: 404 });
  }
  if (!googleOAuthConfigured()) {
    return fail("config_error", "config_error");
  }

  const providerError = request.nextUrl.searchParams.get("error") || "";
  if (providerError) {
    return fail("oauth_provider_error", reasonForProviderError(providerError), {
      error: safeGoogleError(providerError) || "provider_error",
    });
  }

  const code = request.nextUrl.searchParams.get("code") || "";
  const state = request.nextUrl.searchParams.get("state") || "";
  const inspected = inspectOAuthState(request.cookies.get(OAUTH_COOKIE)?.value, state);
  if (!inspected.ok) return fail(inspected.stage, "state_mismatch");
  if (!code) return fail("oauth_provider_error", "missing_code");

  const body = new URLSearchParams({
    code,
    client_id: googleClientId(),
    client_secret: googleClientSecret(),
    redirect_uri: `${authOrigin()}/api/auth/google/callback`,
    grant_type: "authorization_code",
    code_verifier: inspected.verifier,
  });
  let accessToken = "";
  try {
    const tokenResponse = await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body,
    });
    if (!tokenResponse.ok) {
      return fail("token_exchange_failed", "token_exchange", {
        status: tokenResponse.status,
        error: await googleErrorCode(tokenResponse),
      });
    }
    const token = (await tokenResponse.json()) as { access_token?: string };
    accessToken = token.access_token || "";
  } catch {
    return fail("network_error", "token_exchange");
  }
  if (!accessToken) return fail("token_exchange_failed", "token_exchange", { status: 200 });

  let profile: { sub?: unknown; email?: unknown; name?: unknown; email_verified?: unknown };
  try {
    const profileResponse = await fetch("https://www.googleapis.com/oauth2/v3/userinfo", {
      headers: { Authorization: `Bearer ${accessToken}` },
    });
    if (!profileResponse.ok) {
      return fail("userinfo_failed", "profile_rejected", {
        status: profileResponse.status,
        error: await googleErrorCode(profileResponse),
      });
    }
    profile = (await profileResponse.json()) as typeof profile;
  } catch {
    return fail("network_error", "profile_rejected");
  }
  if (!googleProfileAllowed(profile)) return fail("profile_not_allowed", "profile_rejected");
  const email = typeof profile.email === "string" ? profile.email : "";
  const name = typeof profile.name === "string" ? profile.name : email;
  const response = NextResponse.redirect(`${authOrigin()}${inspected.next}`);
  response.cookies.set(SESSION_COOKIE, signSession({ uid: profile.sub, email, name }), cookieFlags(60 * 60 * 24 * 7));
  response.cookies.set(OAUTH_COOKIE, "", cookieFlags(0));
  return response;
}
