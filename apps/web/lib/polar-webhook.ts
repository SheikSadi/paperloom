import { fetchIdentityToken } from "./gcp-identity";

const FORWARD = ["webhook-id", "webhook-timestamp", "webhook-signature", "content-type"];
export const MAX_WEBHOOK_BYTES = 1_000_000;

function jsonError(status: number, detail: string): Response {
  return new Response(JSON.stringify({ detail }), {
    status,
    headers: { "content-type": "application/json" },
  });
}

export async function forwardPolarWebhook(options: {
  request: Request;
  apiUrl: string;
  storage: string;
  fetchImpl?: typeof fetch;
  now?: () => number;
}): Promise<Response> {
  const origin = (options.apiUrl || "http://localhost:8000").replace(/\/$/, "");
  const target = `${origin}/api/billing/webhooks/polar`;
  let body: ArrayBuffer;
  try {
    body = await options.request.arrayBuffer();
  } catch {
    return jsonError(502, "Could not read the webhook body.");
  }
  if (body.byteLength > MAX_WEBHOOK_BYTES) {
    return jsonError(413, "Polar webhook body is too large.");
  }
  const headers = new Headers();
  for (const name of FORWARD) {
    const value = options.request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const hosted = options.storage.trim().toLowerCase() === "gcp";
  const fetchImpl = options.fetchImpl ?? fetch;
  if (hosted) {
    try {
      const identity = await fetchIdentityToken(origin, {
        fetchImpl,
        now: options.now,
      });
      headers.set("authorization", `Bearer ${identity}`);
    } catch {
      return jsonError(503, "Could not authorize the webhook call.");
    }
  }
  let upstream: Response;
  try {
    upstream = await fetchImpl(target, {
      method: "POST",
      headers,
      body,
      redirect: "manual",
    });
  } catch {
    return jsonError(502, "Could not reach the billing API.");
  }
  const outgoing = new Headers();
  const contentType = upstream.headers.get("content-type");
  if (contentType) outgoing.set("content-type", contentType);
  try {
    return new Response(await upstream.arrayBuffer(), { status: upstream.status, headers: outgoing });
  } catch {
    return jsonError(502, "Could not read the billing API response.");
  }
}
