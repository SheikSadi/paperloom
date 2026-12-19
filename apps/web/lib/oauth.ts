import { authOrigin } from "@/lib/session";
import type { AuthErrorReason } from "@/lib/auth-ui";

export type { AuthErrorReason };
export { AUTH_ERROR_REASONS, isAuthErrorReason } from "@/lib/auth-ui";

export type OAuthFailureStage =
  | "missing_oauth_cookie"
  | "state_mismatch"
  | "oauth_provider_error"
  | "token_exchange_failed"
  | "userinfo_failed"
  | "profile_not_allowed"
  | "network_error"
  | "config_error";

const SAFE_ERROR = /^[A-Za-z0-9._-]{1,64}$/;
const TOKENISH = /[A-Za-z0-9_\-.]{24,}/g;

export function authErrorRedirect(reason: AuthErrorReason): string {
  return `${authOrigin()}/?auth=error&reason=${encodeURIComponent(reason)}`;
}

export function reasonForProviderError(error: string): AuthErrorReason {
  return error === "access_denied" ? "access_denied" : "config_error";
}

export function safeGoogleError(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const text = value.trim();
  if (!text || !SAFE_ERROR.test(text)) return undefined;
  return text;
}

export function safeGoogleErrorDescription(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const text = value.trim().slice(0, 200).replace(TOKENISH, "[redacted]");
  return text || undefined;
}

export function logOAuthFailure(fields: {
  stage: OAuthFailureStage;
  status?: number;
  error?: string;
  error_description?: string;
}): void {
  const payload: Record<string, string | number> = {
    event: "oauth_callback_failed",
    stage: fields.stage,
  };
  if (typeof fields.status === "number") payload.status = fields.status;
  if (fields.error) payload.error = fields.error;
  if (fields.error_description) payload.error_description = fields.error_description;
  console.error(JSON.stringify(payload));
}
