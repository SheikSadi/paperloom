"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { BYOK_SETTINGS_HREF, LOCAL_SETUP_URL } from "@/lib/managed-cap";
import type { BillingOptions, BillingPack, BillingTopup } from "@/lib/types";

type Rail = "polar" | "bd";

export function BuyCreditsModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const previouslyFocused = useRef<HTMLElement | null>(null);
  const [options, setOptions] = useState<BillingOptions | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [packId, setPackId] = useState<string>("");
  const [rail, setRail] = useState<Rail>("polar");
  const [provider, setProvider] = useState<"bkash" | "nagad">("bkash");
  const [trxId, setTrxId] = useState("");
  const [sender, setSender] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    previouslyFocused.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeRef.current?.focus();
    let cancelled = false;
    setLoadError(null);
    api<BillingOptions>("/api/billing/options")
      .then((body) => {
        if (cancelled) return;
        setOptions(body);
        setPackId((current) => current || body.packs[0]?.id || "");
      })
      .catch((err: unknown) => {
        if (!cancelled) setLoadError(err instanceof Error ? err.message : "Billing options are unavailable.");
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !dialogRef.current) return;
      const focusable = dialogRef.current.querySelectorAll<HTMLElement>(
        'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
      );
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (open) return;
    previouslyFocused.current?.focus();
  }, [open]);

  if (!open) return null;

  const packs = options?.packs ?? [];
  const selected = packs.find((pack) => pack.id === packId) ?? packs[0] ?? null;
  const merchant =
    provider === "nagad" ? options?.nagad_merchant_number : options?.bkash_merchant_number;
  const merchantReady = provider === "nagad" ? options?.nagad_enabled : options?.bkash_enabled;

  async function startPolar() {
    if (!selected) return;
    setError(null);
    setNotice(null);
    setBusy("polar");
    try {
      const result = await api<{ url: string }>("/api/billing/checkout", {
        method: "POST",
        body: JSON.stringify({ pack_id: selected.id }),
      });
      if (!isHttpsCheckoutUrl(result.url)) {
        throw new Error("Checkout did not return a secure Polar URL.");
      }
      window.location.assign(result.url);
    } catch (err) {
      setError(checkoutMessage(err, options));
      setBusy(null);
    }
  }

  async function submitTopup() {
    if (!selected) return;
    setError(null);
    setNotice(null);
    setBusy("topup");
    try {
      const created = await api<{ status: string; amount_bdt: number; provider: string }>("/api/billing/bd-topup", {
        method: "POST",
        body: JSON.stringify({
          provider,
          pack_id: selected.id,
          trx_id: trxId.trim(),
          sender: sender.trim(),
        }),
      });
      setTrxId("");
      setNotice(
        `Top-up submitted for ${created.amount_bdt} BDT via ${created.provider}. Status: ${created.status}. Credits appear after verification.`,
      );
      const refreshed = await api<BillingOptions>("/api/billing/options");
      setOptions(refreshed);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not submit that top-up.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center p-4 sm:items-center">
      <button
        type="button"
        aria-label="Close buy credits"
        className="absolute inset-0 bg-ink/40"
        onClick={onClose}
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="relative z-10 max-h-[90dvh] w-full max-w-lg overflow-y-auto rounded-2xl border border-line bg-sheet p-6 shadow-sheet"
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-pine">Hosted desk</p>
            <h2 id={titleId} className="mt-2 font-display text-3xl tracking-tight">
              Buy more credits
            </h2>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            className="rounded-full border border-line px-3 py-1.5 text-sm"
          >
            Close
          </button>
        </div>

        <p className="mt-3 text-sm leading-6 text-muted">
          Free managed spend{" "}
          <span className="text-ink">
            ${options?.managed_spend_usd ?? "0.00"} / ${options?.managed_spend_cap_usd ?? "1.00"}
          </span>
          . Paid credit balance{" "}
          <span className="text-ink">${options?.credit_balance_usd ?? "0.00"}</span>.
        </p>

        {loadError ? <p className="mt-4 text-sm text-clay">{loadError}</p> : null}

        <fieldset className="mt-5">
          <legend className="text-sm font-medium">Credit pack</legend>
          <div className="mt-2 flex flex-wrap gap-2">
            {packs.map((pack) => (
              <PackButton
                key={pack.id}
                pack={pack}
                selected={selected?.id === pack.id}
                onSelect={() => setPackId(pack.id)}
              />
            ))}
          </div>
        </fieldset>

        <div className="mt-5 flex gap-2" role="tablist" aria-label="Payment method">
          <TabButton selected={rail === "polar"} onClick={() => setRail("polar")}>
            International (Card / Apple Pay)
          </TabButton>
          <TabButton selected={rail === "bd"} onClick={() => setRail("bd")}>
            Bangladesh (bKash / Nagad)
          </TabButton>
        </div>

        {rail === "polar" ? (
          <div className="mt-4 rounded-xl border border-line bg-white/40 p-4" role="tabpanel">
            <p className="text-sm leading-6 text-muted">
              Pay with a card or Apple Pay through Polar.sh. Checkout opens on Polar, then returns to Settings.
            </p>
            {options && !options.polar_enabled ? (
              <div className="mt-3 text-sm leading-6">
                <p className="text-clay">{options.polar_message}</p>
                <FallbackLinks />
              </div>
            ) : (
              <button
                type="button"
                disabled={!selected || busy !== null}
                onClick={() => void startPolar()}
                className="mt-4 rounded-full bg-pine px-4 py-2 text-sm text-sheet disabled:opacity-60"
              >
                {busy === "polar" ? "Opening Polar…" : `Pay ${selected?.label ?? ""} with Polar.sh`}
              </button>
            )}
          </div>
        ) : (
          <div className="mt-4 rounded-xl border border-line bg-white/40 p-4" role="tabpanel">
            <div className="flex gap-2">
              <TabButton selected={provider === "bkash"} onClick={() => setProvider("bkash")}>
                bKash
              </TabButton>
              <TabButton selected={provider === "nagad"} onClick={() => setProvider("nagad")}>
                Nagad
              </TabButton>
            </div>
            {merchantReady && merchant ? (
              <p className="mt-3 text-sm leading-6">{bdTopupInstructionText(selected?.amount_bdt, merchant)}</p>
            ) : (
              <p className="mt-3 text-sm leading-6 text-clay">
                {provider === "nagad" ? "Nagad" : "bKash"} is not configured on this desk yet. Use the other
                payment rail, your own API key, or run PaperLoom locally.
              </p>
            )}
            <form
              className="mt-4 grid gap-3"
              onSubmit={(event) => {
                event.preventDefault();
                void submitTopup();
              }}
            >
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
              <label className="text-sm">
                <span className="mb-1 block text-muted">Transaction ID (TrxID)</span>
                <input
                  value={trxId}
                  onChange={(event) => setTrxId(event.target.value)}
                  className="w-full rounded-xl border border-line bg-white/70 px-3 py-2"
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
              <button
                type="submit"
                disabled={!selected || busy !== null}
                className="rounded-full border border-line px-4 py-2 text-sm disabled:opacity-60"
              >
                {busy === "topup" ? "Submitting…" : "Submit TrxID"}
              </button>
            </form>
            <TopupStatus rows={options?.topups ?? []} />
          </div>
        )}

        {notice ? <p className="mt-4 text-sm text-pine">{notice}</p> : null}
        {error ? (
          <div className="mt-4 text-sm text-clay">
            <p>{error}</p>
            <FallbackLinks />
          </div>
        ) : null}
      </div>
    </div>
  );
}

function PackButton({
  pack,
  selected,
  onSelect,
}: {
  pack: BillingPack;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      className={
        selected
          ? "rounded-full bg-pine px-4 py-2 text-sm text-sheet"
          : "rounded-full border border-line px-4 py-2 text-sm"
      }
    >
      {pack.label}
      {pack.amount_bdt ? ` · ${pack.amount_bdt} BDT` : ""}
    </button>
  );
}

function TabButton({
  selected,
  onClick,
  children,
}: {
  selected: boolean;
  onClick: () => void;
  children: string;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={selected}
      onClick={onClick}
      className={
        selected
          ? "rounded-full bg-pine px-3 py-1.5 text-sm text-sheet"
          : "rounded-full border border-line bg-sheet px-3 py-1.5 text-sm"
      }
    >
      {children}
    </button>
  );
}

function FallbackLinks() {
  return (
    <p className="mt-2 flex flex-wrap gap-3 text-sm">
      <Link href={BYOK_SETTINGS_HREF} className="text-pine underline">
        Use your own API key
      </Link>
      <a href={LOCAL_SETUP_URL} className="underline" target="_blank" rel="noreferrer">
        Run PaperLoom locally
      </a>
    </p>
  );
}

function TopupStatus({ rows }: { rows: BillingTopup[] }) {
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

export function bdTopupInstructionText(
  amountBdt: number | string | null | undefined,
  merchant: string,
): string {
  return `Use Send Money to send ${amountBdt ?? "—"} BDT to ${merchant} (Personal), then submit your sender number and TrxID.`;
}

export function isHttpsCheckoutUrl(value: string): boolean {
  try {
    return new URL(value).protocol === "https:";
  } catch {
    return false;
  }
}

function checkoutMessage(err: unknown, options: BillingOptions | null): string {
  if (err instanceof ApiError) {
    if (err.payload?.code === "polar_unconfigured") {
      return err.payload.message || options?.polar_message || err.message;
    }
    return err.message;
  }
  return err instanceof Error ? err.message : "Checkout could not be started.";
}
