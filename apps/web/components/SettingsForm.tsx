"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { BillingPanel } from "@/components/BillingPanel";
import { ManagedCapNotice } from "@/components/ManagedCapNotice";
import { useSession } from "@/components/SessionProvider";
import { TopBar } from "@/components/TopBar";
import { api, ApiError } from "@/lib/api";
import {
  GEMINI_FLASH,
  GEMINI_MODELS,
  GEMINI_MODEL_LABELS,
  resolveGeminiModel,
} from "@/lib/gemini-models";
import { deskStorage, isHostedDesk } from "@/lib/settings-mode";
import { PersonalizationToggle } from "@/components/PersonalizationToggle";
import type { MemoryView, SettingsView, SmokeResult } from "@/lib/types";

type Status = { tone: "idle" | "checking" | "ok" | "bad"; text: string };

export function SettingsForm() {
  const session = useSession();
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const [provider, setProvider] = useState("openai");
  const [baseUrl, setBaseUrl] = useState("https://api.openai.com/v1");
  const [model, setModel] = useState("gpt-4o-mini");
  const [apiKey, setApiKey] = useState("");
  const [exaKey, setExaKey] = useState("");
  const [xToken, setXToken] = useState("");
  const [status, setStatus] = useState<Status>({ tone: "idle", text: "Not checked" });
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [memory, setMemory] = useState("");
  const [memoryRevision, setMemoryRevision] = useState(0);
  const [previousMemory, setPreviousMemory] = useState("");
  const [conflictMarkdown, setConflictMarkdown] = useState<string | null>(null);
  const [memoryMax, setMemoryMax] = useState(8000);
  const [personalization, setPersonalization] = useState(true);
  const [memoryNotice, setMemoryNotice] = useState<string | null>(null);
  const [memoryError, setMemoryError] = useState<string | null>(null);

  useEffect(() => {
    if (!settings) return;
    const id = window.location.hash.replace(/^#/, "");
    if (!id) return;
    const frame = window.requestAnimationFrame(() => {
      document.getElementById(id)?.scrollIntoView({ block: "start" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [settings]);

  useEffect(() => {
    let cancelled = false;
    api<SettingsView>("/api/settings")
      .then((view) => {
        if (cancelled) return;
        setSettings(view);
        setProvider(view.provider);
        setBaseUrl(view.base_url);
        setModel(view.provider === "gemini" ? resolveGeminiModel(view.model) : view.model);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Settings are unavailable.");
      });
    api<MemoryView>("/api/memory")
      .then((view) => {
        if (cancelled) return;
        setMemory(view.markdown);
        setMemoryRevision(view.revision || 0);
        setPreviousMemory(view.previous_markdown || "");
        setMemoryMax(view.max_chars || 8000);
        setPersonalization(view.personalization);
      })
      .catch((err: unknown) => {
        if (!cancelled) setMemoryError(err instanceof Error ? err.message : "Memory is unavailable.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function saveMemory() {
    setMemoryNotice(null);
    setMemoryError(null);
    try {
      const view = await api<MemoryView>("/api/memory", {
        method: "PUT",
        body: JSON.stringify({ markdown: memory, revision: memoryRevision }),
      });
      setMemory(view.markdown);
      setMemoryRevision(view.revision || 0);
      setPreviousMemory(view.previous_markdown || "");
      setPersonalization(view.personalization);
      setConflictMarkdown(null);
      setMemoryNotice("Memory saved.");
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        try {
          const latest = await api<MemoryView>("/api/memory");
          setConflictMarkdown(latest.markdown);
          setMemoryRevision(latest.revision || 0);
          setPreviousMemory(latest.previous_markdown || "");
          setPersonalization(latest.personalization);
        } catch {
          /* Keep the draft if the latest version cannot be loaded. */
        }
        setMemoryError("Memory changed elsewhere. Your draft is still below. Choose which version to save.");
        return;
      }
      setMemoryError(err instanceof Error ? err.message : "Could not save memory.");
    }
  }

  async function restorePreviousMemory() {
    setMemoryNotice(null);
    setMemoryError(null);
    try {
      const view = await api<MemoryView>("/api/memory", {
        method: "PUT",
        body: JSON.stringify({ restore_previous: true, revision: memoryRevision }),
      });
      setMemory(view.markdown);
      setMemoryRevision(view.revision || 0);
      setPreviousMemory(view.previous_markdown || "");
      setMemoryNotice("Restored the previous memory.");
    } catch (err) {
      setMemoryError(err instanceof Error ? err.message : "Could not restore memory.");
    }
  }

  async function savePersonalization(next: boolean) {
    setPersonalization(next);
    setMemoryError(null);
    try {
      const view = await api<MemoryView>("/api/memory", {
        method: "PUT",
        body: JSON.stringify({ personalization: next }),
      });
      setPersonalization(view.personalization);
    } catch (err) {
      setPersonalization(!next);
      setMemoryError(err instanceof Error ? err.message : "Could not update personalization.");
    }
  }

  async function save() {
    setNotice(null);
    setError(null);
    const body: Record<string, string> = {
      provider,
      base_url: baseUrl,
      model,
    };
    if (apiKey.trim()) body.api_key = apiKey.trim();
    if (exaKey.trim()) body.exa_api_key = exaKey.trim();
    if (xToken.trim()) body.x_bearer_token = xToken.trim();
    try {
      const view = await api<SettingsView>("/api/settings", {
        method: "PUT",
        body: JSON.stringify(body),
      });
      setSettings(view);
      setApiKey("");
      setExaKey("");
      setXToken("");
      setNotice("Saved on this desk.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save settings.");
    }
  }

  async function clearSecret(field: "api_key" | "exa_api_key" | "x_bearer_token") {
    setError(null);
    try {
      const view = await api<SettingsView>("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ [field]: "" }),
      });
      setSettings(view);
      setNotice("Removed the saved secret.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not clear that secret.");
    }
  }

  async function smoke() {
    setStatus({ tone: "checking", text: "Checking…" });
    setError(null);
    try {
      const result = await api<SmokeResult>("/api/settings/smoke-test", {
        method: "POST",
        body: JSON.stringify({
          provider,
          base_url: baseUrl,
          model,
          ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
        }),
      });
      setStatus({
        tone: result.ok ? "ok" : "bad",
        text: result.ok ? "Reachable" : result.detail,
      });
    } catch (err) {
      setStatus({
        tone: "bad",
        text: err instanceof Error ? err.message : "Smoke test failed.",
      });
    }
  }

  const storage = deskStorage(session.storage, settings?.storage);
  const hydrated = settings != null;
  const local = !isHostedDesk(storage);
  const managedGemini = hydrated && !local && provider === "gemini";
  const geminiModels = GEMINI_MODELS;
  const selectedGemini = resolveGeminiModel(model);

  if (!hydrated) {
    return (
      <div className="min-h-dvh overflow-x-hidden">
        <TopBar
          trailing={
            <Link
              href="/"
              className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-sm px-1.5 hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
            >
              Desk
            </Link>
          }
        />
        <main className="mx-auto grid w-full max-w-5xl gap-6 px-5 py-10 sm:px-8">
          <div className="grid gap-6 lg:grid-cols-[1.3fr_0.7fr]">
            <section className="rounded-2xl border border-line bg-sheet p-6 shadow-sheet" aria-busy="true">
              <p className="text-xs font-semibold uppercase tracking-[0.18em] text-pine">Settings</p>
              <h1 className="mt-2 font-display text-4xl tracking-tight">Loading this desk…</h1>
              <div className="mt-6 space-y-3">
                <div className="h-10 rounded-xl bg-room" />
                <div className="h-10 rounded-xl bg-room" />
                <div className="h-10 rounded-xl bg-room" />
              </div>
              {error ? <p className="mt-4 text-sm text-clay">{error}</p> : null}
            </section>
            <aside className="rounded-2xl border border-dashed border-line bg-sheet/70 p-6" aria-busy="true">
              <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted">Managed reading</p>
              <h2 className="mt-2 font-display text-3xl tracking-tight">
                {local ? "Checking this desk…" : "Hosted desk."}
              </h2>
              <p className="mt-3 text-sm leading-6 text-muted">Reading storage and billing for this account.</p>
              <dl className="mt-6 space-y-3 text-sm">
                <Row label="Storage" value="…" />
                <Row label="Billing" value="…" />
              </dl>
            </aside>
          </div>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-dvh overflow-x-hidden">
      <TopBar
        trailing={
          <Link
            href="/"
            className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-sm px-1.5 hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
          >
            Desk
          </Link>
        }
      />
      <main className="mx-auto grid w-full max-w-5xl min-w-0 gap-6 px-5 py-10 sm:px-8">
        <div className="grid gap-6 lg:grid-cols-[1.3fr_0.7fr]">
        <section id="byok" className="min-w-0 scroll-mt-6 rounded-2xl border border-line bg-sheet p-6 shadow-sheet">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-pine">Bring your own model</p>
          <h1 className="mt-2 font-display text-4xl tracking-tight">Settings</h1>
          <p className="mt-3 max-w-xl text-sm leading-6 text-muted">
            {local
              ? "This local desk can use Ollama or any OpenAI-compatible server, including loopback URLs. A blank API key is sent as the placeholder ollama. Keys stay out of the logs."
              : "PaperLoom sends the key only to the base URL you name, after refusing private and link-local addresses. Keys stay out of the logs."}
          </p>

          <form
            className="mt-6 space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <label className="block text-sm">
              <span className="mb-1 block text-muted">Provider</span>
              <select
                value={provider}
                onChange={(event) => {
                  const next = event.target.value;
                  setProvider(next);
                  if (next === "gemini" && !local && !(geminiModels as readonly string[]).includes(resolveGeminiModel(model))) {
                    setModel(GEMINI_FLASH);
                  } else if (next === "gemini" && !local) {
                    setModel(resolveGeminiModel(model));
                  }
                }}
                className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
              >
                <option value="openai">OpenAI-compatible</option>
                <option value="gemini">Gemini managed</option>
              </select>
            </label>
            {managedGemini ? null : (
            <label className="block text-sm">
              <span className="mb-1 block text-muted">Base URL</span>
              <input
                value={baseUrl}
                onChange={(event) => setBaseUrl(event.target.value)}
                className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
                placeholder="https://api.openai.com/v1"
                autoComplete="off"
                spellCheck={false}
              />
            </label>
            )}
            <label className="block text-sm">
              <span className="mb-1 block text-muted">Model</span>
              {managedGemini ? (
                <select
                  value={selectedGemini}
                  onChange={(event) => setModel(event.target.value)}
                  className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
                >
                  {geminiModels.map((id) => (
                    <option key={id} value={id}>
                      {GEMINI_MODEL_LABELS[id]}
                    </option>
                  ))}
                </select>
              ) : (
              <input
                value={model}
                onChange={(event) => setModel(event.target.value)}
                className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
                placeholder="gpt-4o-mini"
                autoComplete="off"
                spellCheck={false}
              />
              )}
            </label>
            {managedGemini ? (
              <p className="text-sm text-muted">
                Gemini 3.8 Flash and Gemini 4 Hydrogen run on Vertex AI in the global location. Usage is metered on your account. A bring-your-own key stays on the OpenAI-compatible provider.
              </p>
            ) : null}
            {managedGemini ? null : (
              <>
                <label className="block text-sm">
                  <span className="mb-1 flex items-center justify-between text-muted">
                    API key
                    {settings?.has_api_key ? <span>Saved {settings.api_key_hint}</span> : <span>Not set</span>}
                  </span>
                  <input
                    type="password"
                    value={apiKey}
                    onChange={(event) => setApiKey(event.target.value)}
                    className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
                    placeholder={settings?.has_api_key ? "Leave blank to keep the saved key" : "sk-…"}
                    autoComplete="off"
                  />
                </label>
                {settings?.has_api_key ? (
                  <button type="button" className="text-sm text-clay" onClick={() => void clearSecret("api_key")}>
                    Clear saved API key
                  </button>
                ) : null}
              </>
            )}

            <div className="space-y-4 border-t border-line pt-4">
                <p className="text-sm text-muted">
                  {local
                    ? "Optional tools for this desk. They are stored locally and never written to logs."
                    : "Optional tools for this account. Saved values are envelope-encrypted. Leave them empty to use the project secrets."}
                </p>
                <SecretField
                  label="Exa API key"
                  hint={settings?.exa_api_key_hint}
                  saved={settings?.has_exa_api_key ?? false}
                  value={exaKey}
                  onChange={setExaKey}
                  onClear={() => void clearSecret("exa_api_key")}
                />
                <SecretField
                  label="X bearer token"
                  hint={settings?.x_bearer_token_hint}
                  saved={settings?.has_x_bearer_token ?? false}
                  value={xToken}
                  onChange={setXToken}
                  onClear={() => void clearSecret("x_bearer_token")}
                />
              </div>

          <div className="mt-6 flex flex-wrap items-center gap-3">
            <button type="submit" className="rounded-full bg-pine px-4 py-2 text-sm text-sheet">
              Save
            </button>
            <button type="button" onClick={() => void smoke()} className="rounded-full border border-line px-4 py-2 text-sm">
              Run smoke test
            </button>
            <StatusBadge status={status} />
          </div>
          {notice ? <p className="mt-4 text-sm text-pine">{notice}</p> : null}
          {error ? <p className="mt-4 text-sm text-clay">{error}</p> : null}
          </form>
        </section>

        <aside className="rounded-2xl border border-dashed border-line bg-sheet/70 p-6">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-muted">Managed reading</p>
          <h2 className="mt-2 font-display text-3xl tracking-tight">
            {local ? "This desk stays local." : "Hosted desk."}
          </h2>
          <p className="mt-3 text-sm leading-6 text-muted">
            {local
              ? "Local mode does not call Gemini or charge credits. The hosted desk at research.ai4pbd.com runs Gemini 3.8 Flash and Gemini 4 Hydrogen on Vertex AI global, with Cloud Run in sheiksadi-dev, us-central1."
              : "Gemini 3.8 Flash and Gemini 4 Hydrogen run on Vertex AI global. Cloud Run, KMS, GCS, and Firestore stay in sheiksadi-dev, us-central1. Bring-your-own keys are envelope-encrypted with Cloud KMS. Each turn is written to your usage log."}
          </p>
          <dl className="mt-6 space-y-3 text-sm">
            <Row label="Storage" value={settings?.storage ?? "…"} />
            <Row label="Billing" value={settings?.billing_enabled ? "Usage log" : "Off"} />
            <Row label="Input tokens" value={String(settings?.usage?.input_tokens ?? 0)} />
            <Row label="Output tokens" value={String(settings?.usage?.output_tokens ?? 0)} />
            {local ? null : (
              <>
                <Row
                  label="Managed AI spend"
                  value={
                    settings?.managed_spend_unavailable
                      ? "Unknown"
                      : `$${settings?.managed_spend_usd ?? "0.00"} / $${settings?.managed_spend_cap_usd ?? "1.00"}`
                  }
                />
                <Row label="Hard block at" value={`$${settings?.managed_spend_block_usd ?? "0.90"}`} />
              </>
            )}
            <Row label="Project" value="sheiksadi-dev" />
            <Row label="Vertex" value="global" />
            <Row label="Region" value="us-central1" />
          </dl>
          <a href="#billing" className="mt-6 inline-block text-sm text-pine">
            Billing and usage
          </a>
          {!local && settings?.managed_spend_unavailable ? (
            <div className="mt-4">
              <ManagedCapNotice compact unavailable message="Managed AI spend could not be verified, so managed Gemini is paused. Use your own API key in Settings, or run PaperLoom locally." />
            </div>
          ) : !local && settings?.managed_spend_blocked ? (
            <div className="mt-4">
              <ManagedCapNotice compact />
            </div>
          ) : null}
        </aside>
        </div>
        <section id="memory" className="min-w-0 scroll-mt-6 rounded-2xl border border-line bg-sheet p-6 shadow-sheet">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-pine">Research memory</p>
          <h2 className="mt-2 font-display text-3xl tracking-tight">Your memory</h2>
          <p className="mt-3 max-w-2xl text-sm leading-6 text-muted">
            {local
              ? "This local desk has no sign-in, so memory belongs to the install and is stored in SQLite. Anyone who can open this desk can read and edit it, the same way papers and settings work today."
              : "Memory is a Markdown note for this account. The assistant may update it when you share lasting research interests, background, or goals. It cannot change keys or other settings."}
          </p>
          <div className="mt-4">
            <PersonalizationToggle enabled={personalization} onChange={(next) => void savePersonalization(next)} />
            <p className="mt-1 text-sm leading-6 text-muted">
              When personalization is off, PaperLoom does not generate suggested questions, does not
              inject memory into chat, and does not let the assistant update memory. Chat still works.
              Memory stays saved here so you can edit it.
            </p>
          </div>
          <label className="mt-4 block text-sm">
            <span className="mb-1 flex items-center justify-between text-muted">
              Memory (Markdown)
              <span>
                {memory.length} / {memoryMax}
              </span>
            </span>
            <textarea
              id="memory-markdown"
              value={memory}
              maxLength={memoryMax}
              rows={10}
              onChange={(event) => setMemory(event.target.value)}
              className="min-h-44 w-full rounded-xl border border-line bg-white/70 px-3 py-2 font-mono text-sm outline-none focus:border-pine"
              spellCheck={false}
            />
          </label>
          {conflictMarkdown !== null ? (
            <div className="mt-3 rounded-xl border border-line bg-room px-3 py-3 text-sm">
              <p className="font-medium">Saved version</p>
              <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap font-mono text-xs">{conflictMarkdown || "(empty)"}</pre>
              <button
                type="button"
                className="mt-3 min-h-11 rounded-full border border-line px-4 py-2 text-sm"
                onClick={() => {
                  setMemory(conflictMarkdown);
                  setConflictMarkdown(null);
                  setMemoryError(null);
                  setMemoryNotice("Loaded the saved version. Your previous draft was replaced.");
                }}
              >
                Use saved version
              </button>
            </div>
          ) : null}
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => void saveMemory()}
              className="min-h-11 rounded-full bg-pine px-4 py-2 text-sm text-sheet"
            >
              Save memory
            </button>
            {previousMemory ? (
              <button
                type="button"
                onClick={() => void restorePreviousMemory()}
                className="min-h-11 rounded-full border border-line px-4 py-2 text-sm"
              >
                Restore previous memory
              </button>
            ) : null}
            {memoryNotice ? <p className="text-sm text-pine">{memoryNotice}</p> : null}
            {memoryError ? <p className="text-sm text-clay">{memoryError}</p> : null}
          </div>
        </section>
        <BillingPanel settings={settings} />
      </main>
    </div>
  );
}

function SecretField({
  label,
  hint,
  saved,
  value,
  onChange,
  onClear,
}: {
  label: string;
  hint: string | null | undefined;
  saved: boolean;
  value: string;
  onChange: (value: string) => void;
  onClear: () => void;
}) {
  return (
    <label className="block text-sm">
      <span className="mb-1 flex items-center justify-between text-muted">
        {label}
        {saved ? <span>Saved {hint}</span> : <span>Not set</span>}
      </span>
      <input
        type="password"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
        placeholder={saved ? "Leave blank to keep the saved value" : ""}
        autoComplete="off"
      />
      {saved ? (
        <button type="button" className="mt-1 text-clay" onClick={onClear}>
          Clear
        </button>
      ) : null}
    </label>
  );
}

function StatusBadge({ status }: { status: Status }) {
  const tone =
    status.tone === "ok"
      ? "bg-[#e5f0eb] text-pine"
      : status.tone === "bad"
        ? "bg-[#f8ece7] text-clay"
        : status.tone === "checking"
          ? "bg-room text-ink"
          : "bg-room text-muted";
  return <span className={`rounded-full px-3 py-1 text-xs ${tone}`}>{status.text}</span>;
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-line/80 pb-2">
      <dt className="text-muted">{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}
