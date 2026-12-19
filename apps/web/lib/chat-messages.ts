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
