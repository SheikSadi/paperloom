import assert from "node:assert/strict";
import test from "node:test";
import { assistantDisplayText, CONTINUE_MESSAGE, isStepLimitPause, STEP_LIMIT_PAUSE } from "./step-limit";
import type { ChatMessage } from "./types";

function assistant(content: string, tools = 0): ChatMessage {
  return {
    id: "m1",
    role: "assistant",
    content,
    citations: [],
    tool_trace: Array.from({ length: tools }, (_, index) => ({
      id: `call_${index}`,
      tool: "search_paper",
      args: {},
      status: "done" as const,
    })),
  };
}

test("pause text is treated as a step-limit stop", () => {
  const message = assistant(STEP_LIMIT_PAUSE, 6);
  assert.equal(isStepLimitPause(message), true);
  assert.equal(assistantDisplayText(message), STEP_LIMIT_PAUSE);
  assert.equal(CONTINUE_MESSAGE, "Continue");
});

test("legacy empty assistant rows with tool chips still count as a pause", () => {
  const message = assistant("", 6);
  assert.equal(isStepLimitPause(message), true);
  assert.equal(assistantDisplayText(message), STEP_LIMIT_PAUSE);
});

test("a partial answer that ends with the pause text still counts as a pause", () => {
  const message = assistant(`Partial answer so far.\n\n${STEP_LIMIT_PAUSE}`, 2);
  assert.equal(isStepLimitPause(message), true);
});

test("a finished answer is not a pause", () => {
  const message = assistant("Self-attention replaces recurrence [p. 1].", 1);
  assert.equal(isStepLimitPause(message), false);
  assert.equal(assistantDisplayText(message), "Self-attention replaces recurrence [p. 1].");
});
