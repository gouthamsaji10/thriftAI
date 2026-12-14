"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type ApiKey } from "@/lib/api";
import { Button, Card, Empty, ErrorNote, Loading, PageHeader, Pill, inputClass } from "@/components/ui";

export default function KeysPage() {
  const [keys, setKeys] = useState<ApiKey[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<ApiKey | null>(null);
  const [showRevoked, setShowRevoked] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      setKeys((await api<{ keys: ApiKey[] }>("keys")).keys);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
  }, [load]);

  const visible = keys?.filter((k) => showRevoked || k.active) ?? [];
  const revokedCount = keys?.filter((k) => !k.active).length ?? 0;

  return (
    <>
      <PageHeader
        title="API keys"
        subtitle="Apps use a Thrift AI key instead of your Anthropic key. Each key belongs to one project and team, so spend is tracked against them."
      />
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[22rem_1fr]">
        <div className="space-y-6">
          <NewKeyForm onCreated={(k) => { setCreated(k); setKeys((prev) => [k, ...(prev ?? [])]); }} />
          {created?.key && <NewKeyNotice apiKey={created} onDone={() => setCreated(null)} />}
        </div>

        <Card
          title="Keys"
          action={
            revokedCount > 0 && (
              <label className="flex items-center gap-2 text-xs text-ink-2">
                <input type="checkbox" checked={showRevoked} onChange={(e) => setShowRevoked(e.target.checked)} className="accent-[#ff2db4]" />
                Show {revokedCount} revoked
              </label>
            )
          }
        >
          {error && <ErrorNote message={error} onRetry={load} />}
          {!keys && !error && <Loading />}
          {keys && visible.length === 0 && <Empty>No keys yet. Create one on the left.</Empty>}
          {visible.length > 0 && (
            <ul className="divide-y divide-line/60">
              {visible.map((k) => (
                <KeyRow key={k.id} apiKey={k} onRevoked={(row) => setKeys((prev) => prev?.map((p) => (p.id === row.id ? row : p)) ?? null)} />
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}

function NewKeyForm({ onCreated }: { onCreated: (k: ApiKey) => void }) {
  const [form, setForm] = useState({ name: "", project: "", team: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onCreated(await api<ApiKey>("keys", { method: "POST", body: JSON.stringify(form) }));
      setForm({ name: "", project: "", team: "" });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const fields = [
    { id: "name", label: "Key name", placeholder: "e.g. Support bot production" },
    { id: "project", label: "Project", placeholder: "e.g. support-bot" },
    { id: "team", label: "Team", placeholder: "e.g. customer-success" },
  ] as const;

  return (
    <Card title="Create a key">
      <form onSubmit={submit} className="space-y-3">
        {fields.map((f) => (
          <div key={f.id}>
            <label htmlFor={`key-${f.id}`} className="block text-xs font-medium text-ink-2">{f.label}</label>
            <input
              id={`key-${f.id}`}
              className={`${inputClass} mt-1`}
              placeholder={f.placeholder}
              value={form[f.id]}
              onChange={(e) => setForm({ ...form, [f.id]: e.target.value })}
              required
              maxLength={200}
            />
          </div>
        ))}
        {error && <p role="alert" className="text-sm text-bad">{error}</p>}
        <Button type="submit" disabled={busy} className="w-full">{busy ? "Creating…" : "Create key"}</Button>
      </form>
    </Card>
  );
}

function NewKeyNotice({ apiKey, onDone }: { apiKey: ApiKey; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    await navigator.clipboard.writeText(apiKey.key ?? "");
    setCopied(true);
  }
  return (
    <div role="status" className="rounded-2xl border border-accent/60 bg-accent/10 p-5 shadow-[0_0_40px_-16px_#ff2db4]">
      <p className="text-sm font-semibold text-ink">Copy this key now</p>
      <p className="mt-1 text-xs text-ink-2">For safety it&apos;s only shown once. If you lose it, revoke it and create a new one.</p>
      <code className="mt-3 block break-all rounded-lg bg-bg px-3 py-2 font-mono text-xs text-ink">{apiKey.key}</code>
      <div className="mt-3 flex gap-2">
        <Button onClick={copy} className="!py-1.5 text-xs">{copied ? "Copied ✓" : "Copy key"}</Button>
        <Button variant="ghost" onClick={onDone} className="!py-1.5 text-xs">I&apos;ve saved it</Button>
      </div>
    </div>
  );
}

function KeyRow({ apiKey: k, onRevoked }: { apiKey: ApiKey; onRevoked: (k: ApiKey) => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function revoke() {
    setBusy(true);
    setError(null);
    try {
      onRevoked(await api<ApiKey>(`keys/${k.id}/revoke`, { method: "POST" }));
      setConfirming(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="flex flex-wrap items-center justify-between gap-3 py-3">
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span className={`font-medium ${k.active ? "text-ink" : "text-ink-3 line-through"}`}>{k.name}</span>
          {!k.active && <Pill tone="bad">Revoked</Pill>}
        </div>
        <div className="mt-0.5 text-xs text-ink-2">
          <code className="font-mono text-ink-3">{k.prefix}…</code> · {k.project} · {k.team}
          {k.created_at && <> · created {new Date(k.created_at).toLocaleDateString("en-AU", { day: "numeric", month: "short", year: "numeric" })}</>}
        </div>
        {error && <p className="mt-1 text-xs text-bad">{error}</p>}
      </div>
      {k.active &&
        (confirming ? (
          <div className="flex items-center gap-2 text-xs">
            <span className="text-ink-2">Apps using it stop working.</span>
            <Button variant="danger" className="!px-3 !py-1 text-xs" disabled={busy} onClick={revoke}>Revoke</Button>
            <Button variant="ghost" className="!px-3 !py-1 text-xs" onClick={() => setConfirming(false)}>Cancel</Button>
          </div>
        ) : (
          <Button variant="ghost" className="!px-3 !py-1 text-xs" onClick={() => setConfirming(true)}>Revoke</Button>
        ))}
    </li>
  );
}
