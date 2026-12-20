const followupInflight = new Map<string, Promise<string[]>>();

export function followupCacheKey(threadId: string, messageId: string): string {
  return `paperloom:followups:${threadId}:${messageId}`;
}

export function readFollowupCache(key: string): string[] | null {
  if (typeof sessionStorage === "undefined") return null;
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return null;
    return asQuestions(JSON.parse(raw) as unknown);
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
  if (!Array.isArray(value)) return [];
  const questions: string[] = [];
  for (const item of value) {
    if (typeof item !== "string") continue;
    const text = item.trim();
    if (!text) continue;
    questions.push(text);
  }
  return questions;
}
