const CODE = /(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g;

function rewriteMath(chunk: string): string {
  return chunk
    .replace(/\\\[([\s\S]+?)\\\]/g, (_match, body: string) => `\n$$\n${body.trim()}\n$$\n`)
    .replace(/\\\(([\s\S]+?)\\\)/g, (_match, body: string) => `$${body}$`)
    .replace(/(^|\n)\$\$([^\n$]+)\$\$(\n|$)/g, (_match, lead: string, body: string, tail: string) => {
      return `${lead}$$\n${body.trim()}\n$$${tail}`;
    });
}

export function prepareAssistantMarkdown(text: string): string {
  return text
    .split(CODE)
    .map((chunk, index) => (index % 2 === 1 ? chunk : rewriteMath(chunk)))
    .join("");
}
