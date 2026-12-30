import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

export type ChangelogEntry = {
  date: string;
  title: string;
  summary: string;
  href: string | null;
  label: string | null;
};

const DATE_HEADING = /^##\s+\[?(\d{4}-\d{2}-\d{2})\]?\s*$/;
const ENTRY_HEADING = /^###\s+(.+?)\s*$/;
const PR_LINK = /\[#(\d+)\]\((https:\/\/github\.com\/[^)]+)\)/;
const BARE_PR = /https:\/\/github\.com\/[^/\s]+\/[^/\s]+\/pull\/(\d+)/;

export function changelogCandidates(cwd = process.cwd()): string[] {
  return [join(cwd, "CHANGELOG.md"), join(cwd, "..", "..", "CHANGELOG.md")];
}

export function readChangelogMarkdown(cwd = process.cwd()): string {
  for (const path of changelogCandidates(cwd)) {
    if (existsSync(path)) return readFileSync(path, "utf8");
  }
  throw new Error("CHANGELOG.md was not found.");
}

export function parseChangelog(markdown: string): ChangelogEntry[] {
  const entries: ChangelogEntry[] = [];
  let date = "";
  let title = "";
  let lines: string[] = [];

  function flush() {
    if (!date || !title) return;
    const body = lines.join("\n").trim();
    const link = body.match(PR_LINK);
    const bare = body.match(BARE_PR);
    const summary = body
      .split("\n")
      .filter((line) => !/^\s*-\s+Pull request:/i.test(line))
      .join(" ")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/\s+/g, " ")
      .trim();
    entries.push({
      date,
      title,
      summary,
      href: link?.[2] ?? (bare ? bare[0] : null),
      label: link ? `PR #${link[1]}` : bare ? `PR #${bare[1]}` : null,
    });
    title = "";
    lines = [];
  }

  for (const raw of markdown.split(/\r?\n/)) {
    const dateMatch = raw.match(DATE_HEADING);
    if (dateMatch) {
      flush();
      date = dateMatch[1] ?? "";
      continue;
    }
    const entryMatch = raw.match(ENTRY_HEADING);
    if (entryMatch) {
      flush();
      title = entryMatch[1] ?? "";
      continue;
    }
    if (title) lines.push(raw);
  }
  flush();
  return entries;
}

export function loadChangelog(): ChangelogEntry[] {
  return parseChangelog(readChangelogMarkdown());
}
