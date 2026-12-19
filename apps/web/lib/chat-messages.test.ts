import assert from "node:assert/strict";
import test from "node:test";
import { dedupeThreadMessages, mergeOptimisticTurn, shouldClearStreamError } from "./chat-messages";
import type { ChatMessage } from "./types";

function message(id: string, role: "user" | "assistant", content: string): ChatMessage {
  return { id, role, content, citations: [], tool_trace: [] };
}

test("reload drops a consecutive duplicate user line", () => {
  const deduped = dedupeThreadMessages([
    message("m1", "user", "What is attention?"),
    message("m2", "user", "What is attention?"),
    message("m3", "assistant", "Add an API key in Settings before asking PaperLoom."),
  ]);
  assert.deepEqual(
    deduped.map((item) => item.id),
    ["m1", "m3"],
  );
});

test("optimistic retry does not keep a second copy of the persisted user line", () => {
  const merged = mergeOptimisticTurn(
    [message("m1", "user", "What is attention?")],
    [message("local-user", "user", "What is attention?"), message("local-assistant", "assistant", "")],
  );
  assert.equal(merged.filter((item) => item.role === "user").length, 1);
});

test("done without an assistant error row keeps the displayed stream error", () => {
  assert.equal(shouldClearStreamError(false, [message("m1", "user", "hello")]), false);
  assert.equal(shouldClearStreamError(false, []), false);
  assert.equal(
    shouldClearStreamError(false, [
      message("m1", "user", "hello"),
      message("m2", "assistant", "That base URL resolves to a blocked address."),
    ]),
    true,
  );
  assert.equal(shouldClearStreamError(true, [message("m1", "user", "hello")]), true);
});
