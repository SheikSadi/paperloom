export const MANAGED_CAP_CODE = "managed_ai_credit_limit";
export const MANAGED_SPEND_UNAVAILABLE_CODE = "managed_ai_spend_unavailable";
export const LOCAL_SETUP_URL = "https://github.com/SheikSadi/paperloom#run-locally-with-ollama";
export const BYOK_SETTINGS_HREF = "/settings#byok";

export const MANAGED_CAP_MESSAGE =
  "The managed AI credit limit has been reached. Use your own API key in Settings, or run PaperLoom locally with Ollama.";

export function isManagedCapCode(code: string | null | undefined): boolean {
  return code === MANAGED_CAP_CODE || code === MANAGED_SPEND_UNAVAILABLE_CODE;
}
