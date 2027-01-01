import { cleanQuestions } from "./questions";

const followupInflight = new Map<string, Promise<string[]>>();

export function followupContentKey(content: string): string {
  const text = content.trim();
  let hash = 2166136261;
  for (let index = 0; index < text.length; index += 1) {
    hash ^= text.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16);
}

/** Stable across the temporary stream id and the saved message id for the same answer. */
export function followupCacheKey(threadId: string, answerIndex: number, content: string): string {
  return `paperloom:followups:${threadId}:${answerIndex}:${followupContentKey(content)}`;
}

export function followupAnswerIndex(messages: { role: string; content: string }[]): number {
  return messages.filter((message) => message.role === "assistant" && message.content.trim()).length;
}

const EMPTY_FOLLOWUPS = "empty";

function cacheHasInvalidFragments(value: unknown): boolean {
  if (!Array.isArray(value)) return true;
  return value.some((item) => typeof item !== "string" || !cleanQuestions([item], 1).length);
}

export function readFollowupCache(key: string): string[] | null {
  if (typeof sessionStorage === "undefined") return null;
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return null;
    if (raw === EMPTY_FOLLOWUPS) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (Array.isArray(parsed) && parsed.length === 0) return [];
    if (cacheHasInvalidFragments(parsed)) {
      sessionStorage.removeItem(key);
      return null;
    }
    return asQuestions(parsed);
  } catch {
    return null;
  }
}

export function writeFollowupCache(key: string, questions: string[]): void {
  if (typeof sessionStorage === "undefined") return;
  try {
    sessionStorage.setItem(key, questions.length ? JSON.stringify(questions) : EMPTY_FOLLOWUPS);
  } catch {
    /* Private mode can refuse session storage. */
  }
}

export function loadFollowupsOnce(key: string, fetcher: () => Promise<string[]>): Promise<string[]> {
  const cached = readFollowupCache(key);
  if (cached) return Promise.resolve(cached);
  const pending = followupInflight.get(key);
  if (pending) return pending;
  const request = fetcher()
    .then((questions) => {
      writeFollowupCache(key, questions);
      return questions;
    })
    .finally(() => {
      followupInflight.delete(key);
    });
  followupInflight.set(key, request);
  return request;
}

export function asQuestions(value: unknown): string[] {
  return cleanQuestions(value, 3);
}
