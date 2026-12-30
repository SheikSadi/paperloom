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

export function readFollowupCache(key: string): string[] | null {
  if (typeof sessionStorage === "undefined") return null;
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return null;
    const questions = asQuestions(JSON.parse(raw) as unknown);
    if (!questions.length) {
      sessionStorage.removeItem(key);
      return null;
    }
    return questions;
  } catch {
    return null;
  }
}

export function writeFollowupCache(key: string, questions: string[]): void {
  if (typeof sessionStorage === "undefined") return;
  try {
    sessionStorage.setItem(key, JSON.stringify(questions));
  } catch {
    /* Private mode can refuse session storage. */
  }
}

export function loadFollowupsOnce(key: string, fetcher: () => Promise<string[]>): Promise<string[]> {
  const cached = readFollowupCache(key);
  if (cached?.length) return Promise.resolve(cached);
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
