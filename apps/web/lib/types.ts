export type Paper = {
  id: string;
  source: string;
  title: string;
  authors: string[];
  abstract: string;
  arxiv_id: string | null;
  published: string | null;
  page_count: number;
  filename: string | null;
  created_at: string;
  updated_at: string;
};

export type ArxivHit = {
  arxiv_id: string;
  title: string;
  authors: string[];
  summary: string;
  published: string | null;
};

export type ToolTrace = {
  id: string;
  tool: string;
  args: Record<string, unknown>;
  result?: unknown;
  status: "running" | "done";
};

export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: number[];
  tool_trace: ToolTrace[];
};

export type SettingsView = {
  storage: string;
  provider: string;
  base_url: string;
  model: string;
  has_api_key: boolean;
  api_key_hint: string | null;
  has_exa_api_key: boolean;
  exa_api_key_hint: string | null;
  has_x_bearer_token: boolean;
  x_bearer_token_hint: string | null;
  billing_enabled: boolean;
  usage: { input_tokens: number; output_tokens: number; events: number };
};

export type SessionView = {
  storage: "local" | "gcp" | string;
  user: { uid: string; email: string; name: string } | null;
};

export type SmokeResult = {
  ok: boolean;
  method: string;
  detail: string;
  reason?: string;
};

export type Quote = {
  text: string;
  page: number;
};
