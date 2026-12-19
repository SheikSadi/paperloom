export type CiteChip = {
  label: string;
  page: number;
};

export type CiteSegment =
  | { type: "text"; value: string }
  | { type: "cite"; label: string; page: number };

const CITE = /\[([^\[\]]+)\]|\(([^()]+)\)/g;
const INNER =
  /^(?:p{1,2}\.\s*)\d+(?:\s*[-–—]\s*\d+)?(?:\s*,\s*(?:p{1,2}\.\s*)?\d+(?:\s*[-–—]\s*\d+)?)*$/i;
const PART = /(?:p{1,2}\.\s*)?(\d+)(?:\s*[-–—]\s*(\d+))?/gi;

export function parseCitation(raw: string): CiteChip[] | null {
  const trimmed = raw.trim();
  const wrapped =
    (trimmed.startsWith("[") && trimmed.endsWith("]")) ||
    (trimmed.startsWith("(") && trimmed.endsWith(")"));
  const inner = wrapped ? trimmed.slice(1, -1).trim() : trimmed;
  if (!INNER.test(inner)) return null;

  const chips: CiteChip[] = [];
  for (const match of inner.matchAll(PART)) {
    const start = Number(match[1]);
    const end = match[2] ? Number(match[2]) : null;
    if (!Number.isInteger(start) || start < 1) return null;
    if (end != null) {
      if (!Number.isInteger(end) || end < start) return null;
      chips.push({ label: `pp. ${start}–${end}`, page: start });
    } else {
      chips.push({ label: `p. ${start}`, page: start });
    }
  }
  return chips.length ? chips : null;
}

export function splitCitations(text: string): CiteSegment[] {
  const segments: CiteSegment[] = [];
  let last = 0;
  for (const match of text.matchAll(CITE)) {
    const start = match.index ?? 0;
    const chips = parseCitation(match[0]);
    if (!chips) continue;
    if (start > last) segments.push({ type: "text", value: text.slice(last, start) });
    for (const chip of chips) {
      segments.push({ type: "cite", label: chip.label, page: chip.page });
    }
    last = start + match[0].length;
  }
  if (last < text.length) segments.push({ type: "text", value: text.slice(last) });
  return segments.length ? segments : [{ type: "text", value: text }];
}
