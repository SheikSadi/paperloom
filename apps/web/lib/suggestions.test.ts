import assert from "node:assert/strict";
import test from "node:test";
import { asQuestions } from "./suggestions";

test("asQuestions keeps non-empty strings", () => {
  assert.deepEqual(asQuestions([" What is attention? ", "", 3, "Why drop recurrence?"]), [
    "What is attention?",
    "Why drop recurrence?",
  ]);
  assert.deepEqual(asQuestions(null), []);
});
