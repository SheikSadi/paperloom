import type { ChatMessage } from "./types";

/** Drop a consecutive repeat of the same user line after a failed turn or reload. */
export function dedupeThreadMessages(messages: ChatMessage[]): ChatMessage[] {
  const out: ChatMessage[] = [];
  for (const message of messages) {
    const previous = out[out.length - 1];
    if (
      previous &&
      previous.role === "user" &&
      message.role === "user" &&
      previous.content === message.content
    ) {
      continue;
    }
    out.push(message);
  }
  return out;
}

export function mergeOptimisticTurn(
  persisted: ChatMessage[],
  optimistic: ChatMessage[],
): ChatMessage[] {
  return dedupeThreadMessages([...persisted, ...optimistic]);
}

/** Keep a stream error on screen unless the turn succeeded or the thread stored it. */
export function shouldClearStreamError(doneOk: boolean, messages: ChatMessage[]): boolean {
  if (doneOk) return true;
  const last = messages[messages.length - 1];
  return Boolean(last && last.role === "assistant" && last.content.trim());
}
