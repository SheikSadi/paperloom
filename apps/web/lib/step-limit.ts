import type { ChatMessage } from "./types";

/** Must match ``STEP_LIMIT_PAUSE`` in ``apps/api/app/agent/react.py``. */
export const STEP_LIMIT_PAUSE =
  "I paused after using my steps. The work above is saved. Continue to keep going from this progress.";

export const CONTINUE_MESSAGE = "Continue";

/** A turn that hit the ReAct step limit, including older empty saves that kept tool chips. */
export function isStepLimitPause(message: ChatMessage): boolean {
  if (message.role !== "assistant") return false;
  const text = message.content.trim();
  if (text.includes(STEP_LIMIT_PAUSE)) return true;
  return !text && message.tool_trace.length > 0;
}

export function assistantDisplayText(message: ChatMessage): string {
  if (message.content.trim()) return message.content;
  if (isStepLimitPause(message)) return STEP_LIMIT_PAUSE;
  return "";
}
