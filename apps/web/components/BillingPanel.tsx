"use client";

import { useEffect, useState } from "react";
import { BuyCreditsModal } from "@/components/BuyCreditsModal";
import { ManagedCapNotice } from "@/components/ManagedCapNotice";
import { useSession } from "@/components/SessionProvider";
import { api } from "@/lib/api";
import { deskStorage, isHostedDesk } from "@/lib/settings-mode";
import type { BillingSummary, SettingsView } from "@/lib/types";

export function BillingPanel({ settings }: { settings: SettingsView | null }) {
  const session = useSession();
  const [billing, setBilling] = useState<BillingSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [provider, setProvider] = useState<"bkash" | "nagad">("bkash");
  const [amount, setAmount] = useState("120");
  const [trxId, setTrxId] = useState("");
  const [sender, setSender] = useState("");
  const [buyOpen, setBuyOpen] = useState(false);

  async function load() {
    const summary = await api<BillingSummary>("/api/billing/summary");
    setBilling(summary);
  }

  useEffect(() => {
    let cancelled = false;
    load()
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Billing is unavailable.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const storage = deskStorage(session.storage, settings?.storage);
  const hydrated = settings != null && billing != null;
  const local = hydrated ? billing?.mode === "local" || !isHostedDesk(storage) : !isHostedDesk(storage);
  const managed = hydrated && !local && settings?.provider === "gemini";

  async function checkout(packId: string) {
    setError(null);
    setNotice(null);
    setBusy(packId);
    try {
      const result = await api<{ url: string }>("/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ pack_id: packId }),
      });
      window.location.assign(result.url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Checkout could not be started.");
      setBusy(null);
    }
  }

  async function submitTopup() {
    setError(null);
    setNotice(null);
    setBusy("topup");
    try {
      await api("/api/billing/bd-topup", {
        method: "POST",
        body: JSON.stringify({
          provider,
          amount_bdt: Number(amount),
          trx_id: trxId.trim(),
          sender: sender.trim(),
        }),
      });
      setTrxId("");
      setNotice("Top-up submitted. It stays pending until it is approved.");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not submit that top-up.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section id="billing" className="min-w-0 scroll-mt-6 rounded-2xl border border-line bg-sheet p-6 shadow-sheet">
      <p className="text-xs font-semibold uppercase tracking-[0.18em] text-pine">Billing & usage</p>
      <h2 className="mt-2 font-display text-3xl tracking-tight">
        {!hydrated ? "Loading billing…" : local ? "This desk is self-hosted." : "Credits and plan"}
      </h2>
      {!hydrated ? (
        <p className="mt-3 max-w-2xl text-sm leading-6 text-muted">Reading the plan and usage for this account.</p>
      ) : local ? (
        <p className="mt-3 max-w-2xl text-sm leading-6 text-muted">
          Self-hosted local mode — unlimited local usage. Nothing is sent to Polar, bKash, or Nagad.
        </p>
      ) : (
        <p className="mt-3 max-w-2xl text-sm leading-6 text-muted">
          Managed Gemini draws on today&apos;s free turns, then on prepaid credits. A saved API key stays on the
          OpenAI-compatible provider and is not metered here.
        </p>
      )}

      <dl className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Plan" value={!hydrated ? "…" : planLabel(billing, local)} />
        <Stat
          label="Credits"
          value={!hydrated ? "…" : local ? "Unlimited" : `$${billing?.credit_balance_usd ?? "0.00"}`}
        />
        <Stat
          label={billing?.mode === "allowlist" ? "Allowlist turns today" : "Free turns today"}
          value={
            !hydrated
              ? "…"
              : local
                ? "Unlimited"
                : billing?.mode === "allowlist"
                  ? `${billing.allowlist_turns_used} / ${billing.allowlist_turns_limit}`
                  : `${billing?.daily_free_turns_used ?? 0} / ${billing?.daily_free_turns_limit ?? 0}`
          }
        />
        <Stat
          label="Model mode"
          value={!hydrated ? "…" : managed ? "Managed Gemini" : "Bring your own key"}
        />
      </dl>

      {hydrated && !local ? (
        <p className="mt-4 text-sm text-muted">
          {billing?.managed_spend_usd == null
            ? "Managed AI spend is unknown until the usage counter can be read."
            : `Managed AI spend $${billing.managed_spend_usd} of $${billing?.managed_spend_cap_usd ?? "1.00"} on this account. Paid credit balance $${billing?.credit_balance_usd ?? "0.00"}. The hosted desk hard-blocks free managed Gemini at $${billing?.managed_spend_block_usd ?? "0.90"} when the paid balance is $0.00. Bring-your-own keys are not counted.`}
        </p>
      ) : null}
      {hydrated && !local && billing?.managed_spend_blocked ? (
        <div className="mt-4">
          <ManagedCapNotice />
        </div>
      ) : null}
      {hydrated && !local ? (
        <div className="mt-4">
          <button
            type="button"
            onClick={() => setBuyOpen(true)}
            className="rounded-full bg-pine px-4 py-2 text-sm text-sheet"
          >
            Buy more credits
          </button>
        </div>
      ) : null}
      <BuyCreditsModal open={buyOpen} onClose={() => setBuyOpen(false)} />

      {local ? (
        <p className="mt-4 text-sm text-muted">
          Local usage this session: {billing?.usage.input_tokens ?? settings?.usage.input_tokens ?? 0} input tokens,{" "}
          {billing?.usage.output_tokens ?? settings?.usage.output_tokens ?? 0} output tokens,{" "}
          {billing?.usage.events ?? settings?.usage.events ?? 0} events.
        </p>
      ) : (
        <div className="mt-6 flex flex-wrap gap-2">
          {(billing?.packs ?? []).map((pack) => (
            <button
              key={pack.id}
              type="button"
              disabled={busy !== null}
              onClick={() => void checkout(pack.id)}
              className="rounded-full bg-pine px-4 py-2 text-sm text-sheet disabled:opacity-60"
            >
              {busy === pack.id ? "Opening…" : `Add ${pack.label}`}
            </button>
          ))}
          {(billing?.plans ?? [])
            .filter((plan) => plan.checkout_ready)
            .map((plan) => (
              <button
                key={plan.id}
                type="button"
                disabled={busy !== null}
                onClick={() => void checkout(plan.id)}
                className="rounded-full border border-line px-4 py-2 text-sm disabled:opacity-60"
              >
                {plan.label}
              </button>
            ))}
        </div>
      )}

      {local ? null : (
        <details className="mt-6 rounded-xl border border-line bg-white/40 px-4 py-3">
          <summary className="cursor-pointer text-sm font-medium">Pay with bKash / Nagad (BD)</summary>
          <form
            className="mt-4 grid gap-3 sm:grid-cols-2"
            onSubmit={(event) => {
              event.preventDefault();
              void submitTopup();
            }}
          >
            <label className="text-sm">
              <span className="mb-1 block text-muted">Provider</span>
              <select
                value={provider}
                onChange={(event) => setProvider(event.target.value === "nagad" ? "nagad" : "bkash")}
                className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
              >
                <option value="bkash">bKash</option>
                <option value="nagad">Nagad</option>
              </select>
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-muted">Amount (BDT)</span>
              <input
                value={amount}
                onChange={(event) => setAmount(event.target.value)}
                inputMode="numeric"
                className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-muted">TrxID</span>
              <input
                value={trxId}
                onChange={(event) => setTrxId(event.target.value)}
                className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
                autoComplete="off"
                spellCheck={false}
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-muted">Sender number</span>
              <input
                value={sender}
                onChange={(event) => setSender(event.target.value)}
                className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
                placeholder="01XXXXXXXXX"
                autoComplete="off"
              />
            </label>
            <div className="sm:col-span-2">
              <button
                type="submit"
                disabled={busy !== null}
                className="rounded-full border border-line px-4 py-2 text-sm disabled:opacity-60"
              >
                {busy === "topup" ? "Submitting…" : "Submit TrxID"}
              </button>
            </div>
          </form>
          <TopupList rows={billing?.topups ?? []} />
        </details>
      )}

      {notice ? <p className="mt-4 text-sm text-pine">{notice}</p> : null}
      {error ? <p className="mt-4 text-sm text-clay">{error}</p> : null}

      <div className="mt-8 grid gap-6 lg:grid-cols-2">
        <UsageTable rows={billing?.usage_events ?? []} />
        <LedgerTable rows={billing?.ledger ?? []} local={local} />
      </div>
    </section>
  );
}

function planLabel(billing: BillingSummary | null, local: boolean): string {
  if (local) return "Local";
  if (!billing) return "…";
  const status = billing.subscription_status && billing.subscription_status !== "none" ? ` · ${billing.subscription_status}` : "";
  return `${billing.plan}${status}`;
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-line/80 bg-white/40 px-3 py-3">
      <dt className="text-xs uppercase tracking-[0.14em] text-muted">{label}</dt>
      <dd className="mt-1 font-display text-2xl tracking-tight">{value}</dd>
    </div>
  );
}

function TopupList({ rows }: { rows: BillingSummary["topups"] }) {
  if (!rows.length) return <p className="mt-3 text-sm text-muted">No top-up requests yet.</p>;
  return (
    <ul className="mt-3 space-y-2 text-sm">
      {rows.map((row) => (
        <li key={row.id} className="flex items-baseline justify-between gap-3 border-b border-line/70 pb-2">
          <span>
            {row.provider} · {row.trx_id} · {row.amount_bdt} BDT
          </span>
          <span className="text-muted">{row.status}</span>
        </li>
      ))}
    </ul>
  );
}

function UsageTable({ rows }: { rows: BillingSummary["usage_events"] }) {
  return (
    <div>
      <h3 className="font-display text-xl">Recent usage</h3>
      {rows.length ? (
        <div className="mt-3 max-w-full overflow-x-auto">
          <table className="w-max min-w-full text-left text-sm">
            <thead className="text-xs uppercase tracking-[0.12em] text-muted">
              <tr>
                <th className="py-2 pr-3 font-medium">When</th>
                <th className="py-2 pr-3 font-medium">Model</th>
                <th className="py-2 pr-3 font-medium">Tokens</th>
                <th className="py-2 font-medium">Cost</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} className="border-t border-line/80">
                  <td className="whitespace-nowrap py-2 pr-3">{shortTime(row.created_at)}</td>
                  <td className="whitespace-nowrap py-2 pr-3">{row.model || row.kind}</td>
                  <td className="whitespace-nowrap py-2 pr-3">
                    {row.input_tokens}/{row.output_tokens}
                  </td>
                  <td className="whitespace-nowrap py-2">{usd(row.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="mt-3 text-sm text-muted">No usage yet.</p>
      )}
    </div>
  );
}

function LedgerTable({ rows, local }: { rows: BillingSummary["ledger"]; local: boolean }) {
  return (
    <div>
      <h3 className="font-display text-xl">Credit ledger</h3>
      {local ? <p className="mt-3 text-sm text-muted">Local mode does not keep a credit balance.</p> : null}
      {rows.length ? (
        <table className="mt-3 w-full text-left text-sm">
          <thead className="text-xs uppercase tracking-[0.12em] text-muted">
            <tr>
              <th className="py-2 font-medium">When</th>
              <th className="py-2 font-medium">Reason</th>
              <th className="py-2 font-medium">Amount</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id} className="border-t border-line/80">
                <td className="py-2 pr-2">{shortTime(row.created_at)}</td>
                <td className="py-2 pr-2">{row.reason || row.source}</td>
                <td className="py-2">{usd(row.amount_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : local ? null : (
        <p className="mt-3 text-sm text-muted">No credit movements yet.</p>
      )}
    </div>
  );
}

function usd(amount: string): string {
  if (amount.startsWith("-")) return `-$${amount.slice(1)}`;
  return `$${amount}`;
}

function shortTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value.replace("T", " ").replace("+00:00", " UTC");
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "UTC",
  }).format(date);
}
