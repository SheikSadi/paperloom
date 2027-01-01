import assert from "node:assert/strict";
import test from "node:test";
import { cleanQuestions, isCleanQuestion } from "./questions";

test("cleanQuestions keeps complete questions and drops JSON fragments", () => {
  assert.equal(isCleanQuestion("How does masked multi-head attention work?"), true);
  assert.equal(isCleanQuestion("What does `attention` mean in [p. 4]?"), true);
  assert.equal(isCleanQuestion("位置エンコーディングはなぜ必要ですか？"), true);
  assert.equal(isCleanQuestion(`${"Why does this paper matter? ".repeat(8)}`.slice(0, 220) + "?"), true);
  assert.equal(isCleanQuestion("```json"), false);
  assert.equal(isCleanQuestion('{"questions": ["How does masked multi'), false);
  assert.equal(isCleanQuestion('{"questions":'), false);
  assert.equal(isCleanQuestion('["What is the main contribution of this paper?"'), false);
  assert.equal(isCleanQuestion('What does [CLS] mean in this tokenizer?'), true);
  const astral = `${"😀".repeat(230)}????`;
  assert.equal([...astral].length <= 240, true);
  assert.equal(astral.length > 240, true);
  assert.equal(isCleanQuestion(`${"😀".repeat(200)}??????`), true);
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
