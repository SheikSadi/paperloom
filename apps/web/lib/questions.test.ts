import assert from "node:assert/strict";
import test from "node:test";
import { cleanQuestions, isCleanQuestion } from "./questions";

test("cleanQuestions keeps complete questions and drops JSON fragments", () => {
  assert.equal(isCleanQuestion("How does masked multi-head attention work?"), true);
  assert.equal(isCleanQuestion("```json"), false);
  assert.equal(isCleanQuestion('{"questions": ["How does masked multi'), false);
  assert.deepEqual(
    cleanQuestions(
      [
        "```json",
        '{"questions": ["How does masked multi',
        "How does masked multi-head attention work?",
        "Why drop recurrence?",
      ],
      3,
    ),
    ["How does masked multi-head attention work?", "Why drop recurrence?"],
  );
});
