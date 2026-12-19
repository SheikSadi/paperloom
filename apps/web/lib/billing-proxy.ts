import { fetchIdentityToken } from "./gcp-identity";

const MAX_BYTES = 1_048_576;

function jsonError(status: number, detail: string): Response {
  return new Response(JSON.stringify({ detail }), {
    status,
    headers: { "content-type": "application/json" },
  });
}

async function readLimitedBody(
  headers: { get(name: string): string | null },
  body: ReadableStream<Uint8Array> | null,
): Promise<Uint8Array | Response> {
  const declared = Number(headers.get("content-length") || "");
  if (Number.isFinite(declared) && declared > MAX_BYTES) {
    await body?.cancel();
    return jsonError(413, "Request body is too large.");
  }
  if (!body) return new Uint8Array();
  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value) continue;
      total += value.byteLength;
      if (total > MAX_BYTES) {
        await reader.cancel();
        return jsonError(413, "Request body is too large.");
      }
      chunks.push(value);
    }
  } catch {
    try {
      await reader.cancel();
    } catch {
      /* the reader is already closed */
    }
    return jsonError(502, "Could not read the request body.");
  }
  const merged = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    merged.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return merged;
}

export async function forwardBillingPublic(options: {
  request: Request;
  apiUrl: string;
  storage: string;
  path: string;
  forwardHeaders: string[];
  fetchImpl?: typeof fetch;
  now?: () => number;
}): Promise<Response> {
  const origin = (options.apiUrl || "http://localhost:8000").replace(/\/$/, "");
  const incoming = new URL(options.request.url);
  const target = `${origin}${options.path}${incoming.search}`;
  const method = options.request.method.toUpperCase();
  let body: ArrayBuffer | undefined;
  if (method !== "GET" && method !== "HEAD") {
    const limited = await readLimitedBody(options.request.headers, options.request.body);
    if (limited instanceof Response) return limited;
    body = limited.buffer.slice(limited.byteOffset, limited.byteOffset + limited.byteLength) as ArrayBuffer;
  }
  const headers = new Headers();
  for (const name of options.forwardHeaders) {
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
      return jsonError(503, "Could not authorize the billing call.");
    }
  }
  let upstream: Response;
  try {
    upstream = await fetchImpl(target, {
      method,
      headers,
      body,
      redirect: "manual",
    });
  } catch {
    return jsonError(502, "Could not reach the billing API.");
  }
  const outgoing = new Headers();
  for (const name of [
    "content-type",
    "x-frame-options",
    "content-security-policy",
    "referrer-policy",
    "cache-control",
  ]) {
    const value = upstream.headers.get(name);
    if (value) outgoing.set(name, value);
  }
  try {
    return new Response(await upstream.arrayBuffer(), { status: upstream.status, headers: outgoing });
  } catch {
    return jsonError(502, "Could not read the billing API response.");
  }
}
