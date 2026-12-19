export type DeskStorage = "local" | "gcp" | string;

export function deskStorage(sessionStorage: DeskStorage | null | undefined, settingsStorage?: string | null): DeskStorage {
  if (settingsStorage === "gcp" || settingsStorage === "local") return settingsStorage;
  if (sessionStorage === "gcp" || sessionStorage === "local") return sessionStorage;
  return sessionStorage || "local";
}

export function isHostedDesk(storage: DeskStorage): boolean {
  return storage === "gcp";
}

export function settingsModeReady(settings: unknown, billing: unknown): boolean {
  return settings != null && billing != null;
}
