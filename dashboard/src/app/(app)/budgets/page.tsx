"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Budget, type BudgetAction, type BudgetAlert, type BudgetOptions } from "@/lib/api";
import { money, timeAgo } from "@/lib/format";
import { FxNote, Money, useFx } from "@/components/fx";
import { Button, Card, Empty, ErrorNote, Loading, PageHeader, Pill, Segmented, inputClass } from "@/components/ui";

// Budgets & alerts: monthly limits per team or project, who hears about them, and what
// happens once a limit is used up (warn by default; switching to Haiku or blocking are
// allowed but come with a clear "not recommended" warning).

type Draft = {
  scope: "team" | "project";
  target: string;
  limit_aud: string;
  thresholds: number[];
  action: BudgetAction;
  emails: string;
  slack_channels: string[];
  teams_channels: string[];
};

function draftFrom(b: Budget): Draft {
  return {
    scope: b.scope,
    target: b.target,
    limit_aud: b.limit_aud,
    thresholds: b.thresholds,
    action: b.action,
    emails: b.emails.join(", "),
    slack_channels: b.slack_channels,
    teams_channels: b.teams_channels,
  };
}

function emptyDraft(o: BudgetOptions): Draft {
  return {
    scope: "team",
    target: "",
    limit_aud: "",
    thresholds: o.default_thresholds,
    action: o.default_action,
    emails: o.default_emails.join(", "),
    slack_channels: [],
    teams_channels: [],
  };
}

function longDate(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en-AU", { day: "numeric", month: "long" });
}

function scopeLabel(b: { scope: string; target: string }): string {
  return `${b.scope === "team" ? "Team" : "Project"} ${b.target}`;
}

export default function BudgetsPage() {
  const [options, setOptions] = useState<BudgetOptions | null>(null);
  const [budgets, setBudgets] = useState<Budget[] | null>(null);
  const [alerts, setAlerts] = useState<BudgetAlert[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<Budget | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [o, b, a] = await Promise.all([
        api<BudgetOptions>("budgets/options"),
        api<{ budgets: Budget[] }>("budgets"),
        api<{ alerts: BudgetAlert[] }>("budget-alerts?limit=20"),
      ]);
      setOptions(o);
      setBudgets(b.budgets);
      setAlerts(a.alerts);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
    // Spend moves as requests come in, so refresh now and then.
    const timer = setInterval(() => {
      api<{ budgets: Budget[] }>("budgets").then((r) => setBudgets(r.budgets)).catch(() => {});
      api<{ alerts: BudgetAlert[] }>("budget-alerts?limit=20").then((r) => setAlerts(r.alerts)).catch(() => {});
    }, 15000);
    return () => clearInterval(timer);
  }, [load]);

  function saved(b: Budget) {
    setBudgets((prev) => {
      const list = prev ?? [];
      return list.some((x) => x.id === b.id) ? list.map((x) => (x.id === b.id ? b : x)) : [...list, b];
    });
    setEditing(null);
  }

  return (
    <>
      <PageHeader
        title="Budgets & alerts"
        subtitle={
          <>
            Monthly spending limits for teams and projects. Months start at midnight on the 1st,{" "}
            {options?.timezone === "Australia/Melbourne" ? "Melbourne time" : options?.timezone ?? "local time"}.
            <FxNote />
          </>
        }
      />
      {error && <ErrorNote message={error} onRetry={load} />}
      {!options && !error && <Loading />}
      {options && (
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-[26rem_1fr]">
          <div className="space-y-6">
            <BudgetForm
              key={editing?.id ?? "new"}
              options={options}
              existing={editing}
              onSaved={saved}
              onCancel={() => setEditing(null)}
            />
            <ChannelsCard options={options} />
          </div>
          <div className="space-y-6">
            <Card title="Budgets">
              {!budgets && <Loading />}
              {budgets && budgets.length === 0 && <Empty>No budgets yet. Add one on the left.</Empty>}
              {budgets && budgets.length > 0 && (
                <ul className="space-y-4">
                  {budgets.map((b) => (
                    <BudgetRow
                      key={b.id}
                      budget={b}
                      options={options}
                      editing={editing?.id === b.id}
                      onEdit={() => setEditing(b)}
                      onChanged={saved}
                      onDeleted={() => {
                        setBudgets((prev) => prev?.filter((x) => x.id !== b.id) ?? null);
                        if (editing?.id === b.id) setEditing(null);
                      }}
                    />
                  ))}
                </ul>
              )}
            </Card>
            <AlertHistory alerts={alerts} />
          </div>
        </div>
      )}
    </>
  );
}

// ----- the form -------------------------------------------------------------------

function BudgetForm({
  options,
  existing,
  onSaved,
  onCancel,
}: {
  options: BudgetOptions;
  existing: Budget | null;
  onSaved: (b: Budget) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState<Draft>(existing ? draftFrom(existing) : emptyDraft(options));
  const [understood, setUnderstood] = useState(existing ? existing.action !== "warn" : false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { rate } = useFx();

  const action = options.actions.find((a) => a.value === draft.action)!;
  const names = draft.scope === "team" ? options.teams : options.projects;
  const limit = Number(draft.limit_aud);
  const needsConsent = draft.action !== "warn" && !understood;

  function set<K extends keyof Draft>(key: K, value: Draft[K]) {
    setDraft((d) => ({ ...d, [key]: value }));
  }

  function toggle(list: "thresholds" | "slack_channels" | "teams_channels", value: never) {
    setDraft((d) => {
      const current = d[list] as unknown[];
      const next = current.includes(value) ? current.filter((v) => v !== value) : [...current, value];
      return { ...d, [list]: list === "thresholds" ? (next as number[]).sort((a, b) => a - b) : next };
    });
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (needsConsent) {
      setError("Please confirm you understand the downside of this option first.");
      return;
    }
    setBusy(true);
    setError(null);
    const body = {
      ...draft,
      emails: draft.emails.split(/[,;\s]+/).map((s) => s.trim()).filter(Boolean),
    };
    try {
      const result = existing
        ? await api<Budget>(`budgets/${existing.id}`, { method: "PATCH", body: JSON.stringify(body) })
        : await api<Budget>("budgets", { method: "POST", body: JSON.stringify(body) });
      onSaved(result);
      if (!existing) {
        setDraft(emptyDraft(options));
        setUnderstood(false);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title={existing ? `Edit budget: ${scopeLabel(existing)}` : "Add a budget"}>
      <form onSubmit={submit} className="space-y-5">
        <div className="space-y-2">
          <Label>Budget for</Label>
          <Segmented
            label="Budget for"
            value={draft.scope}
            options={[
              { value: "team", label: "A team" },
              { value: "project", label: "A project" },
            ]}
            onChange={(v) => set("scope", v)}
          />
          <input
            className={inputClass}
            list="budget-targets"
            placeholder={draft.scope === "team" ? "Team name, e.g. cx" : "Project name, e.g. support-bot"}
            value={draft.target}
            onChange={(e) => set("target", e.target.value)}
            aria-label={draft.scope === "team" ? "Team name" : "Project name"}
            required
          />
          <datalist id="budget-targets">
            {names.map((n) => (
              <option key={n} value={n} />
            ))}
          </datalist>
          <Hint>Names come from your API keys. {names.length > 0 ? `Known: ${names.slice(0, 6).join(", ")}${names.length > 6 ? "…" : ""}.` : ""}</Hint>
        </div>

        <div className="grid grid-cols-[1fr_auto] items-end gap-3">
          <div className="space-y-2">
            <Label htmlFor="limit">Monthly limit (A$)</Label>
            <input
              id="limit"
              className={inputClass}
              inputMode="decimal"
              placeholder="500"
              value={draft.limit_aud}
              onChange={(e) => set("limit_aud", e.target.value.replace(/[^\d.]/g, ""))}
              required
            />
          </div>
          <div className="pb-2 text-xs text-ink-3">
            {limit > 0 ? `≈ ${money(limit / rate, "USD")}` : "Period: monthly"}
          </div>
        </div>

        <fieldset className="space-y-2">
          <legend className="text-xs font-medium text-ink-2">Send an alert when spend reaches</legend>
          <div className="flex flex-wrap gap-2">
            {options.thresholds.map((t) => {
              const on = draft.thresholds.includes(t);
              return (
                <button
                  type="button"
                  key={t}
                  role="checkbox"
                  aria-checked={on}
                  onClick={() => toggle("thresholds", t as never)}
                  className={`rounded-full px-3 py-1 text-xs font-medium tabular transition ${
                    on ? "glow-gradient text-white" : "border border-line bg-surface-2 text-ink-2 hover:text-ink"
                  }`}
                >
                  {t}%
                </button>
              );
            })}
          </div>
          <Hint>Each alert is sent once a month. Default: 80% and 100%.</Hint>
        </fieldset>

        <fieldset className="space-y-2">
          <legend className="text-xs font-medium text-ink-2">When the limit is used up</legend>
          <div className="space-y-2">
            {options.actions.map((a) => (
              <label
                key={a.value}
                className={`flex cursor-pointer gap-3 rounded-xl border px-3 py-2.5 text-sm transition ${
                  draft.action === a.value ? "border-accent bg-accent/10" : "border-line bg-surface-2 hover:border-line/100"
                }`}
              >
                <input
                  type="radio"
                  name="action"
                  value={a.value}
                  checked={draft.action === a.value}
                  onChange={() => {
                    set("action", a.value);
                    setUnderstood(false);
                  }}
                  className="mt-1 accent-[#ff2db4]"
                />
                <span>
                  <span className="flex flex-wrap items-center gap-2 font-medium">
                    {a.label}
                    {a.recommended ? <Pill tone="good">Recommended</Pill> : <Pill tone="warn">Not recommended</Pill>}
                  </span>
                  <span className="mt-0.5 block text-xs text-ink-2">{a.summary}</span>
                </span>
              </label>
            ))}
          </div>
          {action.warning && (
            <div role="alert" className="rounded-xl border border-warn/50 bg-warn/10 p-3 text-xs text-ink">
              <p className="font-semibold text-warn">⚠ {action.label}: read this first</p>
              <p className="mt-1 leading-relaxed">{action.warning}</p>
              <label className="mt-2 flex items-center gap-2 font-medium">
                <input type="checkbox" checked={understood} onChange={(e) => setUnderstood(e.target.checked)} className="accent-[#ff2db4]" />
                I understand, use this anyway
              </label>
            </div>
          )}
        </fieldset>

        <fieldset className="space-y-3">
          <legend className="text-xs font-medium text-ink-2">Who gets the alerts</legend>
          <div className="space-y-1.5">
            <Label htmlFor="emails">Email addresses</Label>
            <input
              id="emails"
              className={inputClass}
              placeholder="name@company.com, other@company.com"
              value={draft.emails}
              onChange={(e) => set("emails", e.target.value)}
            />
          </div>
          <ChannelPicker
            label="Slack channels"
            names={options.channels.slack}
            chosen={draft.slack_channels}
            onToggle={(n) => toggle("slack_channels", n as never)}
            missing="No Slack channels set up yet. Add THRIFT_SLACK_WEBHOOKS to .env."
          />
          <ChannelPicker
            label="Microsoft Teams channels"
            names={options.channels.teams}
            chosen={draft.teams_channels}
            onToggle={(n) => toggle("teams_channels", n as never)}
            missing="No Teams channels set up yet. Add THRIFT_TEAMS_WEBHOOKS to .env."
          />
        </fieldset>

        {error && <p role="alert" className="text-sm text-bad">{error}</p>}
        <div className="flex gap-2">
          <Button type="submit" disabled={busy || needsConsent}>
            {busy ? "Saving…" : existing ? "Save changes" : "Add budget"}
          </Button>
          {existing && (
            <Button type="button" variant="ghost" onClick={onCancel}>
              Cancel
            </Button>
          )}
        </div>
      </form>
    </Card>
  );
}

function ChannelPicker({
  label,
  names,
  chosen,
  onToggle,
  missing,
}: {
  label: string;
  names: string[];
  chosen: string[];
  onToggle: (name: string) => void;
  missing: string;
}) {
  return (
    <div className="space-y-1.5">
      <div className="text-xs text-ink-2">{label}</div>
      {names.length === 0 ? (
        <Hint>{missing}</Hint>
      ) : (
        <div className="flex flex-wrap gap-x-4 gap-y-1.5">
          {names.map((n) => (
            <label key={n} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={chosen.includes(n)} onChange={() => onToggle(n)} className="accent-[#ff2db4]" />
              {n}
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

// ----- one budget -------------------------------------------------------------------

function BudgetRow({
  budget: b,
  options,
  editing,
  onEdit,
  onChanged,
  onDeleted,
}: {
  budget: Budget;
  options: BudgetOptions;
  editing: boolean;
  onEdit: () => void;
  onChanged: (b: Budget) => void;
  onDeleted: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [testResult, setTestResult] = useState<Record<string, string> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const action = options.actions.find((a) => a.value === b.action);
  const pct = b.status.percent;
  const firstAlert = Math.min(...b.thresholds);
  const barTone = pct >= 100 ? "bg-bad" : pct >= firstAlert ? "bg-warn" : "glow-gradient";
  const recipients = [
    ...b.emails,
    ...b.slack_channels.map((c) => `Slack #${c}`),
    ...b.teams_channels.map((c) => `Teams ${c}`),
  ];

  async function run<T>(fn: () => Promise<T>) {
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className={`rounded-2xl border bg-surface-2 p-4 ${editing ? "border-accent" : "border-line/70"} ${b.enabled ? "" : "opacity-70"}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-semibold">{scopeLabel(b)}</h3>
            <Pill tone={b.action === "warn" ? "neutral" : b.action === "downgrade" ? "warn" : "bad"}>{action?.label}</Pill>
            {!b.enabled && <Pill>Paused</Pill>}
            {b.status.action_active && (
              <Pill tone="bad">{b.action === "block" ? "Blocking requests now" : "Sending requests to Haiku now"}</Pill>
            )}
          </div>
          <div className="mt-1 text-sm text-ink-2">
            <Money usd={b.status.spend_usd} className="font-medium text-ink" /> of{" "}
            <span className="tabular font-medium text-ink">{money(Number(b.limit_aud), "AUD")}</span> this month
          </div>
        </div>
        <div className="text-right">
          <div className={`text-2xl font-semibold tabular ${pct >= 100 ? "text-bad" : pct >= firstAlert ? "text-warn" : ""}`}>{pct.toFixed(0)}%</div>
          <div className="text-[11px] text-ink-3">resets {longDate(b.status.resets_on)}</div>
        </div>
      </div>

      <div className="relative mt-3 h-2.5 rounded-full bg-surface-3" role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100} aria-label={`${scopeLabel(b)} budget used`}>
        <div className={`h-full rounded-full ${barTone}`} style={{ width: `${Math.min(pct, 100)}%` }} />
        {b.thresholds.filter((t) => t < 100).map((t) => (
          <span key={t} className="absolute -top-0.5 h-3.5 w-0.5 rounded bg-ink/70" style={{ left: `${t}%` }} title={`Alert at ${t}%`} />
        ))}
      </div>
      <div className="mt-1.5 text-[11px] text-ink-3">Alerts at {b.thresholds.map((t) => `${t}%`).join(", ")}</div>

      <div className="mt-3 text-xs text-ink-2">
        <span className="text-ink-3">Alerts go to: </span>
        {recipients.length > 0 ? recipients.join(", ") : <span className="text-warn">nobody yet. Edit to add someone.</span>}
      </div>
      {b.updated_by && (
        <div className="mt-1 text-[11px] text-ink-3">
          Last changed by {b.updated_by} {b.updated_at ? timeAgo(b.updated_at) : ""}
        </div>
      )}

      <div className="mt-3 flex flex-wrap gap-2">
        <Button variant="ghost" className="!px-3 !py-1.5 !text-xs" onClick={onEdit} disabled={busy}>Edit</Button>
        <Button
          variant="ghost"
          className="!px-3 !py-1.5 !text-xs"
          disabled={busy || recipients.length === 0}
          onClick={() => run(async () => setTestResult((await api<{ deliveries: Record<string, string> }>(`budgets/${b.id}/test`, { method: "POST" })).deliveries))}
        >
          Send Alert
        </Button>
        <Button
          variant="ghost"
          className="!px-3 !py-1.5 !text-xs"
          disabled={busy}
          onClick={() => run(async () => onChanged(await api<Budget>(`budgets/${b.id}`, { method: "PATCH", body: JSON.stringify({ enabled: !b.enabled }) })))}
        >
          {b.enabled ? "Pause" : "Resume"}
        </Button>
        {!confirmDelete ? (
          <Button variant="danger" className="!px-3 !py-1.5 !text-xs" disabled={busy} onClick={() => setConfirmDelete(true)}>Delete</Button>
        ) : (
          <span className="flex items-center gap-2 text-xs">
            Delete this budget and its alert history?
            <Button
              variant="danger"
              className="!px-3 !py-1.5 !text-xs"
              disabled={busy}
              onClick={() => run(async () => { await api(`budgets/${b.id}`, { method: "DELETE" }); onDeleted(); })}
            >
              Yes, delete
            </Button>
            <Button variant="ghost" className="!px-3 !py-1.5 !text-xs" onClick={() => setConfirmDelete(false)}>Keep it</Button>
          </span>
        )}
      </div>
      {error && <p role="alert" className="mt-2 text-xs text-bad">{error}</p>}
      {testResult && (
        <div className="mt-3 rounded-xl border border-line/70 bg-surface p-3 text-xs">
          <div className="mb-1.5 font-medium">Alert results</div>
          <Deliveries deliveries={testResult} />
        </div>
      )}
    </li>
  );
}

function Deliveries({ deliveries }: { deliveries: Record<string, string> }) {
  const entries = Object.entries(deliveries);
  if (entries.length === 0) return <span className="text-ink-3">Nothing to send to.</span>;
  return (
    <ul className="flex flex-wrap gap-1.5">
      {entries.map(([where, result]) => (
        <li key={where}>
          <Pill tone={result === "sent" ? "good" : "bad"} title={result}>
            {result === "sent" ? "✓" : "✕"} {where.replace(/^email:test-inbox$/, "test inbox").replace(/^(email|slack|teams):/, "")}
            {result !== "sent" && <span className="font-normal">: {result.replace(/^failed: /, "")}</span>}
          </Pill>
        </li>
      ))}
    </ul>
  );
}

// ----- channels and history ----------------------------------------------------------

function ChannelsCard({ options }: { options: BudgetOptions }) {
  const { email, slack, teams } = options.channels;
  return (
    <Card title="Alert channels">
      <dl className="space-y-3 text-sm">
        <div>
          <dt className="text-xs text-ink-3">Email</dt>
          <dd className="mt-0.5">
            {email.resend ? (
              <span>Sent by Resend from <span className="text-ink-2">{email.from}</span></span>
            ) : (
              <span className="text-warn">Real email isn&apos;t set up yet. Add THRIFT_RESEND_API_KEY to .env.</span>
            )}
            {email.test_inbox && <div className="text-xs text-ink-3">A copy of every email also goes to the test inbox at localhost:8025.</div>}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-ink-3">Slack</dt>
          <dd className="mt-0.5">{slack.length ? slack.join(", ") : <span className="text-ink-3">None set up</span>}</dd>
        </div>
        <div>
          <dt className="text-xs text-ink-3">Microsoft Teams</dt>
          <dd className="mt-0.5">{teams.length ? teams.join(", ") : <span className="text-ink-3">None set up</span>}</dd>
        </div>
      </dl>
      <Hint className="mt-4">
        Passwords, API keys and webhook links live in the .env file on the server, never in the dashboard.
        Channels named demo-… go to the pretend Slack/Teams at localhost:8002.
      </Hint>
    </Card>
  );
}

function AlertHistory({ alerts }: { alerts: BudgetAlert[] | null }) {
  const rows = useMemo(() => alerts ?? [], [alerts]);
  return (
    <Card title="Alerts sent">
      {!alerts && <Loading />}
      {alerts && rows.length === 0 && <Empty>No alerts sent yet.</Empty>}
      {rows.length > 0 && (
        <ul className="divide-y divide-line/60">
          {rows.map((a) => (
            <li key={a.id} className="py-3 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                <span>
                  <Pill tone={a.threshold >= 100 ? "bad" : "warn"}>{a.threshold}%</Pill>{" "}
                  <span className="font-medium">{scopeLabel(a)}</span>{" "}
                  <span className="text-ink-2">
                    {money(Number(a.spend_aud), "AUD")} of {money(Number(a.limit_aud), "AUD")}
                  </span>
                </span>
                <span className="text-[11px] text-ink-3">{timeAgo(a.created_at)}</span>
              </div>
              <div className="mt-1.5">
                <Deliveries deliveries={a.deliveries} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// ----- small bits ----------------------------------------------------------------------

function Label({ children, htmlFor }: { children: React.ReactNode; htmlFor?: string }) {
  return (
    <label htmlFor={htmlFor} className="block text-xs font-medium text-ink-2">
      {children}
    </label>
  );
}

function Hint({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <p className={`text-xs text-ink-3 ${className}`}>{children}</p>;
}
