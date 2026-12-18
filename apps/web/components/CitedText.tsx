import type { ReactNode } from "react";

const CITE = /\[p\.\s*(\d+)\]/gi;

export function CitedText({
  text,
  onJump,
}: {
  text: string;
  onJump: (page: number) => void;
}) {
  const parts: ReactNode[] = [];
  let last = 0;
  let index = 0;
  for (const match of text.matchAll(CITE)) {
    const start = match.index ?? 0;
    if (start > last) parts.push(text.slice(last, start));
    const page = Number(match[1]);
    parts.push(
      <button
        key={`${start}-${index}`}
        type="button"
        className="cite"
        onClick={() => onJump(page)}
      >
        p. {page}
      </button>,
    );
    last = start + match[0].length;
    index += 1;
  }
  if (last < text.length) parts.push(text.slice(last));
  return <div className="answer font-display text-[1.05rem] leading-7">{parts}</div>;
}
