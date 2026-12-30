import assert from "node:assert/strict";
import test from "node:test";
import {
  asQuestions,
  followupAnswerIndex,
  followupCacheKey,
  loadFollowupsOnce,
  writeFollowupCache,
} from "./suggestions";

test("asQuestions keeps clean questions and drops JSON fragments", () => {
  assert.deepEqual(asQuestions([" What is attention? ", "", 3, "Why drop recurrence?", "```json", '{"questions": ["How does masked multi']), [
    "What is attention?",
    "Why drop recurrence?",
  ]);
  assert.deepEqual(asQuestions(null), []);
});

test("follow-up cache key stays the same when a temporary id is replaced by the saved id", () => {
  const streamed = [
    { id: "local-user-1", role: "user", content: "What is attention?" },
    { id: "local-assistant-1", role: "assistant", content: "Self-attention replaces recurrence [p. 1]." },
  ];
  const saved = [
    { id: "m_user", role: "user", content: "What is attention?" },
    { id: "m_saved", role: "assistant", content: "Self-attention replaces recurrence [p. 1]." },
  ];
  const streamedKey = followupCacheKey("t_1", followupAnswerIndex(streamed), streamed[1].content);
  const savedKey = followupCacheKey("t_1", followupAnswerIndex(saved), saved[1].content);
  assert.equal(streamedKey, savedKey);
  assert.equal(streamedKey.includes("local-assistant"), false);
  assert.equal(streamedKey.includes("m_saved"), false);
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
      removeItem: (key: string) => {
        store.delete(key);
      },
    },
  });
  const key = followupCacheKey("t_cache", 1, "Self-attention replaces recurrence.");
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

test("a cached empty follow-up list is a hit and does not refetch", async () => {
  const store = new Map<string, string>();
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => {
        store.set(key, value);
      },
      removeItem: (key: string) => {
        store.delete(key);
      },
    },
  });
  const key = followupCacheKey("t_empty", 1, "Self-attention replaces recurrence.");
  writeFollowupCache(key, []);
  assert.equal(store.get(key), "empty");
  let calls = 0;
  const questions = await loadFollowupsOnce(key, async () => {
    calls += 1;
    return ["Which page supports that claim?"];
  });
  assert.deepEqual(questions, []);
  assert.equal(calls, 0);
});

test("cached JSON fragments are dropped and fetched again", async () => {
  const store = new Map<string, string>();
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => {
        store.set(key, value);
      },
      removeItem: (key: string) => {
        store.delete(key);
      },
    },
  });
  const key = followupCacheKey("t_bad", 1, "Self-attention replaces recurrence.");
  store.set(key, JSON.stringify(["```json", '{"questions": ["How does masked multi']));
  let calls = 0;
  const questions = await loadFollowupsOnce(key, async () => {
    calls += 1;
    return ["Which page supports that claim?"];
  });
  assert.deepEqual(questions, ["Which page supports that claim?"]);
  assert.equal(calls, 1);
});

test("replacing a temporary assistant id does not start a second follow-up call", async () => {
  const store = new Map<string, string>();
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => {
        store.set(key, value);
      },
      removeItem: (key: string) => {
        store.delete(key);
      },
    },
  });
  let calls = 0;
  const fetcher = async () => {
    calls += 1;
    return ["Which page supports that claim?", "How does this compare?"];
  };
  const content = "Self-attention replaces recurrence [p. 1].";
  const streamedKey = followupCacheKey("t_swap", 1, content);
  const savedKey = followupCacheKey("t_swap", 1, content);
  const first = await loadFollowupsOnce(streamedKey, fetcher);
  const second = await loadFollowupsOnce(savedKey, fetcher);
  assert.deepEqual(second, first);
  assert.equal(calls, 1);
});
