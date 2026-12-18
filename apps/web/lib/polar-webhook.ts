import { fetchIdentityToken } from "./gcp-identity";

const FORWARD = ["webhook-id", "webhook-timestamp", "webhook-signature", "content-type"];

export async function forwardPolarWebhook(options: {
  request: Request;
  apiUrl: string;
  storage: string;
  fetchImpl?: typeof fetch;
  now?: () => number;
}): Promise<Response> {
  const origin = (options.apiUrl || "http://localhost:8000").replace(/\/$/, "");
  const target = `${origin}/api/billing/webhooks/polar`;
  const headers = new Headers();
  for (const name of FORWARD) {
    const value = options.request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const hosted = options.storage.trim().toLowerCase() === "gcp";
  if (hosted) {
    const identity = await fetchIdentityToken(origin, {
      fetchImpl: options.fetchImpl,
      now: options.now,
    });
    headers.set("authorization", `Bearer ${identity}`);
  }
  const body = await options.request.arrayBuffer();
  const fetchImpl = options.fetchImpl ?? fetch;
  const upstream = await fetchImpl(target, {
    method: "POST",
    headers,
    body,
    redirect: "manual",
  });
  const outgoing = new Headers();
  const contentType = upstream.headers.get("content-type");
  if (contentType) outgoing.set("content-type", contentType);
  return new Response(await upstream.arrayBuffer(), { status: upstream.status, headers: outgoing });
}
