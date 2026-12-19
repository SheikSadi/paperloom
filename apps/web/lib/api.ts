export type ApiErrorDetail = {
  code?: string;
  message?: string;
  actions?: string[];
  byok_settings_path?: string;
  local_setup_url?: string;
  cap_usd?: string;
  block_at_usd?: string;
  spent_usd?: string;
  scope?: string;
};

export class ApiError extends Error {
  status: number;
  code: string | null;
  payload: ApiErrorDetail | null;

  constructor(status: number, message: string, payload: ApiErrorDetail | null = null) {
    super(message);
    this.status = status;
    this.code = payload?.code ?? null;
    this.payload = payload;
  }
}

function detailFromBody(body: unknown): { message: string; payload: ApiErrorDetail | null } {
  if (!body || typeof body !== "object" || !("detail" in body)) {
    return { message: "", payload: null };
  }
  const detail = (body as { detail: unknown }).detail;
  if (typeof detail === "string") {
    return { message: detail, payload: null };
  }
  if (detail && typeof detail === "object") {
    const payload = detail as ApiErrorDetail;
    const message = typeof payload.message === "string" ? payload.message : "";
    return { message, payload };
  }
  return { message: "", payload: null };
}

async function errorMessage(response: Response): Promise<{ message: string; payload: ApiErrorDetail | null }> {
  try {
    const parsed = detailFromBody(await response.json());
    if (parsed.message) return parsed;
    if (parsed.payload) {
      return { message: parsed.payload.message || `Request failed (${response.status})`, payload: parsed.payload };
    }
  } catch {
    /* non-JSON error body */
  }
  return { message: `Request failed (${response.status})`, payload: null };
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, { ...init, headers });
  if (!response.ok) {
    const parsed = await errorMessage(response);
    throw new ApiError(response.status, parsed.message, parsed.payload);
  }
  return (await response.json()) as T;
}

export async function streamChat(
  body: { paper_id: string; message: string; thread_id?: string | null },
  onEvent: (event: string, data: unknown) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch("/api/agent/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok || !response.body) {
    const parsed = await errorMessage(response);
    throw new ApiError(response.status, parsed.message, parsed.payload);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      emitFrame(frame, onEvent);
    }
  }
  if (buffer.trim()) emitFrame(buffer, onEvent);
}

function emitFrame(frame: string, onEvent: (event: string, data: unknown) => void) {
  let event = "message";
  const dataLines: string[] = [];
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  }
  if (!dataLines.length) return;
  const raw = dataLines.join("\n");
  try {
    onEvent(event, JSON.parse(raw) as unknown);
  } catch {
    onEvent(event, { message: raw });
  }
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
