export const MANAGED_CAP_CODE = "managed_ai_credit_limit";
export const MANAGED_SPEND_UNAVAILABLE_CODE = "managed_ai_spend_unavailable";
export const MANAGED_SPEND_BUSY_CODE = "managed_ai_spend_busy";
export const LOCAL_SETUP_URL = "https://github.com/SheikSadi/paperloom#run-locally-with-ollama";
export const BYOK_SETTINGS_HREF = "/settings#byok";

export const MANAGED_CAP_MESSAGE =
  "The managed AI credit limit has been reached. Buy more credits, use your own API key in Settings, or run PaperLoom locally with Ollama.";
export const MANAGED_SPEND_UNAVAILABLE_MESSAGE =
  "Managed AI spend could not be verified, so managed Gemini is paused. Use your own API key in Settings, or run PaperLoom locally.";
export const MANAGED_SPEND_BUSY_MESSAGE = "Managed AI is busy with another request. Retry in a moment.";

export function isManagedCapCode(code: string | null | undefined): boolean {
  return (
    code === MANAGED_CAP_CODE ||
    code === MANAGED_SPEND_UNAVAILABLE_CODE ||
    code === MANAGED_SPEND_BUSY_CODE
  );
}
