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
  managed_spend_usd?: string | null;
  managed_spend_cap_usd?: string;
  managed_spend_block_usd?: string;
  managed_spend_blocked?: boolean;
  managed_spend_scope?: string | null;
  global_managed_spend_usd?: string | null;
  managed_spend_unavailable?: boolean;
  credit_balance_usd?: string | null;
  credit_balance_microusd?: number | null;
};

export type SessionView = {
  storage: "local" | "gcp" | string;
  user: { uid: string; email: string; name: string } | null;
};

export type BillingPack = {
  id: string;
  label: string;
  microusd: number;
  usd: string;
  amount_bdt?: number;
  checkout_ready: boolean;
  kind: string;
};

export type BillingUsage = {
  id: string;
  created_at: string | null;
  kind: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  cost_microusd: number;
  cost_usd: string;
};

export type BillingLedgerEntry = {
  id: string;
  created_at: string | null;
  amount_microusd: number;
  amount_usd: string;
  reason: string;
  source: string;
};

export type BillingTopup = {
  id: string;
  provider: string;
  amount_bdt: number;
  trx_id: string;
  status: string;
  created_at: string | null;
};

export type BillingSummary = {
  mode: "local" | "free" | "credits" | "allowlist" | string;
  plan: string;
  subscription_status: string;
  credit_balance_microusd: number;
  credit_balance_usd: string;
  daily_free_turns_used: number;
  daily_free_turns_limit: number;
  daily_free_turns_remaining: number;
  allowlist_turns_used: number;
  allowlist_turns_limit: number;
  current_period_end: string | null;
  message: string | null;
  packs: BillingPack[];
  plans: { id: string; label: string; plan: string; checkout_ready: boolean }[];
  usage_events: BillingUsage[];
  ledger: BillingLedgerEntry[];
  topups: BillingTopup[];
  usage: { input_tokens: number; output_tokens: number; events: number };
  managed_spend_usd?: string | null;
  managed_spend_microusd?: number | null;
  managed_spend_unavailable?: boolean;
  managed_spend_cap_usd?: string;
  managed_spend_block_usd?: string;
  managed_spend_block_ratio?: number;
  global_managed_spend_usd?: string;
  global_managed_spend_microusd?: number;
  managed_spend_blocked?: boolean;
  managed_spend_scope?: string | null;
  polar_enabled?: boolean;
  polar_message?: string | null;
  bkash_enabled?: boolean;
  nagad_enabled?: boolean;
  bkash_merchant_number?: string | null;
  nagad_merchant_number?: string | null;
  bdt_per_usd?: number;
  byok_settings_path?: string;
  local_setup_url?: string;
};

export type BillingOptions = {
  mode: string;
  credit_balance_microusd: number;
  credit_balance_usd: string;
  managed_spend_usd?: string | null;
  managed_spend_cap_usd?: string;
  managed_spend_block_usd?: string;
  managed_spend_blocked?: boolean;
  packs: BillingPack[];
  polar_enabled?: boolean;
  polar_message?: string | null;
  bkash_enabled?: boolean;
  nagad_enabled?: boolean;
  bkash_merchant_number?: string | null;
  nagad_merchant_number?: string | null;
  bdt_per_usd?: number;
  byok_settings_path?: string;
  local_setup_url?: string;
  topups: BillingTopup[];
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

export type MemoryView = {
  markdown: string;
  personalization: boolean;
  updated_at: string;
  revision: number;
  previous_markdown: string;
  max_chars: number;
};

export type SuggestionView = {
  questions: string[];
  personalization: boolean;
  kind: "opening" | "followup" | string;
};
