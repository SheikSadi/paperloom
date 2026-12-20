export const GITHUB_REPO = "SheikSadi/paperloom";
export const APP_VERSION = "0.1.0";

export const ISSUE_TEMPLATES = {
  bug: "bug_report.yml",
  feature: "feature_request.yml",
  question: "question.yml",
} as const;

export type IssueTemplateKind = keyof typeof ISSUE_TEMPLATES;

export const SECURITY_POLICY_URL = `https://github.com/${GITHUB_REPO}/blob/main/SECURITY.md`;

const NEW_ISSUE_URL = `https://github.com/${GITHUB_REPO}/issues/new`;

export function deskModeLabel(storage: string | null | undefined): string {
  return storage === "gcp" ? "Hosted desk" : "Local desk (STORAGE=local)";
}

export function githubNewIssueUrl({
  kind,
  storage,
  version = APP_VERSION,
}: {
  kind: IssueTemplateKind;
  storage: string | null | undefined;
  version?: string;
}): string {
  const url = new URL(NEW_ISSUE_URL);
  url.searchParams.set("template", ISSUE_TEMPLATES[kind]);
  url.searchParams.set("desk-mode", deskModeLabel(storage));
  url.searchParams.set("app-version", version);
  return url.toString();
}

export function githubTemplateChooserUrl(): string {
  return NEW_ISSUE_URL;
}
