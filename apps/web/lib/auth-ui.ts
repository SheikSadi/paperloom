export const AUTH_ERROR_REASONS = [
  "access_denied",
  "state_mismatch",
  "token_exchange",
  "profile_rejected",
  "config_error",
  "missing_code",
] as const;

export type AuthErrorReason = (typeof AUTH_ERROR_REASONS)[number];

export function isAuthErrorReason(value: string | null | undefined): value is AuthErrorReason {
  return AUTH_ERROR_REASONS.includes(value as AuthErrorReason);
}

export function authErrorMessage(reason: string | null | undefined): string {
  switch (reason) {
    case "access_denied":
      return "Google sign-in was cancelled or denied. You can try again when you are ready.";
    case "state_mismatch":
      return "This sign-in attempt expired or did not match the original request. Try signing in again.";
    case "token_exchange":
      return "Google could not finish signing you in. Try again in a moment.";
    case "profile_rejected":
      return "That Google account cannot use this hosted desk. Sign in with a verified Google account.";
    case "config_error":
      return "Google sign-in is not configured correctly on this desk. Try again later.";
    case "missing_code":
      return "Google did not return an authorization code. Try signing in again.";
    default:
      return "Sign-in did not complete. Try again.";
  }
}

export function deskFlags(storage: string, user: { uid: string } | null): { hosted: boolean; signedOut: boolean } {
  const hosted = storage === "gcp";
  return { hosted, signedOut: hosted && !user };
}
