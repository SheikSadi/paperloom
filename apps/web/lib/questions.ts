const QUESTION_MIN_CHARS = 12;
const QUESTION_MAX_CHARS = 240;
const QUESTION_END = /[?\uFF1F]['"]?$/;
const UNSAFE_QUESTION = /```|[{}]|"questions"\s*:/i;
const JSON_DEBRIS = /\[\s*["']|["']\s*\]/;

function charCount(text: string): number {
  return [...text].length;
}

export function isCleanQuestion(value: string): boolean {
  const text = value.trim().replace(/\s+/g, " ");
  const length = charCount(text);
  if (length < QUESTION_MIN_CHARS || length > QUESTION_MAX_CHARS) return false;
  if (!QUESTION_END.test(text)) return false;
  if (UNSAFE_QUESTION.test(text)) return false;
  if (JSON_DEBRIS.test(text)) return false;
  if (text.toLowerCase() === "json" || text.toLowerCase() === "```json") return false;
  return true;
}

export function cleanQuestions(value: unknown, limit = 3): string[] {
  if (!Array.isArray(value)) return [];
  const questions: string[] = [];
  const seen = new Set<string>();
  for (const item of value) {
    if (typeof item !== "string") continue;
    const text = item.trim().replace(/\s+/g, " ");
    if (!isCleanQuestion(text)) continue;
    const key = text.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    questions.push(text);
    if (questions.length >= limit) break;
  }
  return questions;
}
