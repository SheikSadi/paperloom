import { splitCitations } from "./citations";

type HastNode = {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HastNode[];
};

const SKIP_TAGS = new Set(["a", "code", "pre", "script", "style", "math"]);

function classNames(node: HastNode): string[] {
  const value = node.properties?.className;
  if (Array.isArray(value)) return value.map(String);
  if (typeof value === "string") return value.split(/\s+/).filter(Boolean);
  return [];
}

function skipNode(node: HastNode): boolean {
  if (node.type !== "element" || !node.tagName) return false;
  if (SKIP_TAGS.has(node.tagName)) return true;
  return classNames(node).some(
    (name) =>
      name === "katex" ||
      name === "katex-display" ||
      name === "katex-error" ||
      name === "math" ||
      name === "math-inline" ||
      name === "math-display" ||
      name === "language-math",
  );
}

function citeButton(label: string, page: number): HastNode {
  return {
    type: "element",
    tagName: "button",
    properties: {
      type: "button",
      className: ["cite"],
      dataCite: "true",
      dataPage: String(page),
      ariaLabel: `Jump to page ${page}`,
    },
    children: [{ type: "text", value: label }],
  };
}

function replaceText(node: HastNode): HastNode[] {
  if (node.type !== "text" || typeof node.value !== "string") return [node];
  const segments = splitCitations(node.value);
  if (segments.length === 1 && segments[0]?.type === "text") return [node];
  return segments.map((segment) =>
    segment.type === "text" ? { type: "text", value: segment.value } : citeButton(segment.label, segment.page),
  );
}

function walk(node: HastNode, skipped: boolean): void {
  if (!node.children) return;
  const nextSkip = skipped || skipNode(node);
  const children: HastNode[] = [];
  for (const child of node.children) {
    if (!nextSkip && child.type === "text") {
      children.push(...replaceText(child));
      continue;
    }
    walk(child, nextSkip);
    children.push(child);
  }
  node.children = children;
}

export function rehypeCitations() {
  return (tree: HastNode) => {
    walk(tree, false);
  };
}
