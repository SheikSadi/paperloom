import assert from "node:assert/strict";
import test from "node:test";
import { asQuestions, followupCacheKey, loadFollowupsOnce, writeFollowupCache } from "./suggestions";

test("asQuestions keeps non-empty strings", () => {
  assert.deepEqual(asQuestions([" What is attention? ", "", 3, "Why drop recurrence?"]), [
    "What is attention?",
    "Why drop recurrence?",
  ]);
  assert.deepEqual(asQuestions(null), []);
});

test("follow-up cache key is stable for one assistant message", () => {
  assert.equal(followupCacheKey("t_1", "m_9"), "paperloom:followups:t_1:m_9");
});

test("loadFollowupsOnce reuses one in-flight request and then the cache", async () => {
  const store = new Map<string, string>();
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => {
        store.set(key, value);
      },
    },
  });
  const key = followupCacheKey("t_cache", "m_cache");
  let calls = 0;
  const fetcher = async () => {
    calls += 1;
    return ["Which page supports that claim?"];
  };
  const [first, second] = await Promise.all([loadFollowupsOnce(key, fetcher), loadFollowupsOnce(key, fetcher)]);
  assert.deepEqual(first, ["Which page supports that claim?"]);
  assert.deepEqual(second, first);
  assert.equal(calls, 1);
  writeFollowupCache(key, first);
  const third = await loadFollowupsOnce(key, fetcher);
  assert.deepEqual(third, first);
  assert.equal(calls, 1);
});
