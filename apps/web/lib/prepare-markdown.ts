const FENCE_OPEN = /^( {0,3})(`{3,}|~{3,})(.*)$/;
const INDENTED = /^(?: {4}|\t)/;

function looksLikeMath(body: string): boolean {
  return /\\[a-zA-Z]+|[\^_=<>]|\\/.test(body) || /[α-ωΑ-Ω]/.test(body);
}

function findClosingDollar(text: string, from: number): number {
  for (let i = from; i < text.length; i += 1) {
    if (text[i] === "\n") return -1;
    if (text[i] === "$" && text[i - 1] !== "\\" && text[i + 1] !== "$" && text[i - 1] !== "$") {
      return i;
    }
  }
  return -1;
}

function escapeCurrencyDollars(chunk: string): string {
  let out = "";
  let i = 0;
  while (i < chunk.length) {
    const char = chunk[i];
    if (char === "$" && chunk[i + 1] === "$") {
      const close = chunk.indexOf("$$", i + 2);
      if (close === -1) {
        out += chunk.slice(i);
        break;
      }
      out += chunk.slice(i, close + 2);
      i = close + 2;
      continue;
    }
    if (char === "$" && chunk[i - 1] !== "\\" && /\d/.test(chunk[i + 1] ?? "")) {
      const close = findClosingDollar(chunk, i + 1);
      if (close !== -1 && looksLikeMath(chunk.slice(i + 1, close))) {
        out += chunk.slice(i, close + 1);
        i = close + 1;
        continue;
      }
      out += "\\$";
      i += 1;
      continue;
    }
    out += char;
    i += 1;
  }
  return out;
}

function rewriteMath(chunk: string): string {
  const rewritten = chunk
    .replace(/\\\[([\s\S]+?)\\\]/g, (_match, body: string) => `\n$$\n${body.trim()}\n$$\n`)
    .replace(/\\\(([\s\S]+?)\\\)/g, (_match, body: string) => `$${body}$`)
    .replace(/(^|\n)\$\$([^\n$]+)\$\$(\n|$)/g, (_match, lead: string, body: string, tail: string) => {
      return `${lead}$$\n${body.trim()}\n$$${tail}`;
    });
  return escapeCurrencyDollars(rewritten);
}

function fenceClose(line: string, marker: string): boolean {
  const trimmed = line.trim();
  return trimmed.length >= marker.length && [...trimmed].every((char) => char === marker[0]);
}

export function prepareAssistantMarkdown(text: string): string {
  const lines = text.split("\n");
  const out: string[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index] ?? "";
    const fence = FENCE_OPEN.exec(line);
    if (fence) {
      const marker = fence[2] ?? "```";
      const block = [line];
      index += 1;
      while (index < lines.length) {
        const next = lines[index] ?? "";
        block.push(next);
        index += 1;
        if (fenceClose(next, marker)) break;
      }
      out.push(block.join("\n"));
      continue;
    }
    if (INDENTED.test(line)) {
      const block = [line];
      index += 1;
      while (index < lines.length && (INDENTED.test(lines[index] ?? "") || (lines[index] ?? "") === "")) {
        if ((lines[index] ?? "") === "" && !INDENTED.test(lines[index + 1] ?? "")) break;
        block.push(lines[index] ?? "");
        index += 1;
      }
      out.push(block.join("\n"));
      continue;
    }
    const prose: string[] = [];
    while (index < lines.length) {
      const current = lines[index] ?? "";
      if (FENCE_OPEN.test(current) || INDENTED.test(current)) break;
      prose.push(current);
      index += 1;
    }
    out.push(rewriteProse(prose.join("\n")));
  }
  return out.join("\n");
}

function rewriteProse(chunk: string): string {
  return chunk
    .split(/(`[^`\n]*`)/g)
    .map((part, index) => (index % 2 === 1 ? part : rewriteMath(part)))
    .join("");
}
