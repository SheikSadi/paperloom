import { fetchIdentityToken } from "./gcp-identity";
import { signUserToken } from "./jwt";

const HOP = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailers",
  "transfer-encoding",
  "upgrade",
  "host",
  "content-length",
  "content-encoding",
]);

export type UpstreamSession = { uid: string; email: string };

export class UpstreamAuthError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function isHopHeader(key: string): boolean {
  return HOP.has(key.toLowerCase());
}

export function proxyRequestHeaders(
  incoming: Headers,
  extras: { authorization?: string; userToken?: string },
): Headers {
  const headers = new Headers();
  incoming.forEach((value, key) => {
    const lower = key.toLowerCase();
    if (
      HOP.has(lower) ||
      lower === "authorization" ||
      lower === "cookie" ||
      lower === "x-paperloom-user-token"
    ) {
      return;
    }
    headers.set(key, value);
  });
  if (extras.authorization) headers.set("authorization", extras.authorization);
  if (extras.userToken) headers.set("x-paperloom-user-token", extras.userToken);
  return headers;
}

export async function buildUpstreamHeaders(options: {
  storage: string;
  incoming: Headers;
  audience: string;
  session: UpstreamSession | null;
  secret: string;
  fetchImpl?: typeof fetch;
  now?: () => number;
}): Promise<Headers> {
  if (options.storage.trim().toLowerCase() !== "gcp") {
    return proxyRequestHeaders(options.incoming, {});
  }
  if (!options.session) {
    throw new UpstreamAuthError(401, "Authentication required.");
  }
  if (!options.secret) {
    throw new UpstreamAuthError(503, "INTERNAL_AUTH_SECRET is not configured.");
  }
  let identity: string;
  try {
    identity = await fetchIdentityToken(options.audience, {
      fetchImpl: options.fetchImpl,
      now: options.now,
    });
  } catch (error) {
    if (error instanceof UpstreamAuthError) throw error;
    throw new UpstreamAuthError(502, "Could not authorize the API call.");
  }
  return proxyRequestHeaders(options.incoming, {
    authorization: `Bearer ${identity}`,
    userToken: signUserToken(options.secret, options.session.uid, options.session.email || ""),
  });
}
