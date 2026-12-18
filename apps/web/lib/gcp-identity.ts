/**
 * Cloud Run identity tokens for the web service account.
 * Local mode must not call this.
 */

export const METADATA_IDENTITY =
  "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity";

type Cache = { token: string; audience: string; expiresAtMs: number };

let cache: Cache | null = null;

export function resetIdentityCache(): void {
  cache = null;
}

export function decodeJwtExpiryMs(token: string, now = Date.now()): number {
  const parts = token.split(".");
  if (parts.length < 2) return now + 45 * 60 * 1000;
  try {
    const payload = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8")) as { exp?: unknown };
    if (typeof payload.exp === "number" && Number.isFinite(payload.exp)) return payload.exp * 1000;
  } catch {
    /* keep the fallback lifetime */
  }
  return now + 45 * 60 * 1000;
}

export async function fetchIdentityToken(
  audience: string,
  deps?: { fetchImpl?: typeof fetch; now?: () => number },
): Promise<string> {
  const now = deps?.now ?? Date.now;
  const current = now();
  if (cache && cache.audience === audience && cache.expiresAtMs - current > 60_000) {
    return cache.token;
  }
  const fetchImpl = deps?.fetchImpl ?? fetch;
  const url = `${METADATA_IDENTITY}?audience=${encodeURIComponent(audience)}`;
  const response = await fetchImpl(url, {
    headers: { "Metadata-Flavor": "Google" },
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(`metadata identity token failed (${response.status})`);
  }
  const token = (await response.text()).trim();
  if (!token) throw new Error("metadata identity token was empty");
  cache = { token, audience, expiresAtMs: decodeJwtExpiryMs(token, current) };
  return token;
}
