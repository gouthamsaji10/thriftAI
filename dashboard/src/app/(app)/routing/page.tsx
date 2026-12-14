"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type ApiKey, type Lock, type LockEstimate, type Summary, type TaskType } from "@/lib/api";
import { ROUTING_MODELS, modelName, timeAgo } from "@/lib/format";
import { Money } from "@/components/fx";
import { Button, Card, Empty, ErrorNote, Loading, ModelBadge, PageHeader, Pill, inputClass } from "@/components/ui";

const TIER_NOTE: Record<string, string> = {
  "claude-haiku-5-5": "cheapest",
  "claude-sonnet-5-5": "mid",
  "claude-opus-5-5": "strongest",
};

export default function RoutingPage() {
  return (
    <>
      <PageHeader
        title="Routing"
        subtitle="Which model each kind of task goes to, and which projects skip automatic routing."
      />
      <div className="space-y-6">
        <TaskTypes />
        <ProjectLocks />
      </div>
    </>
  );
}

// ----- task types ------------------------------------------------------------

function TaskTypes() {
  const [types, setTypes] = useState<TaskType[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ slug: string; name: string } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setTypes((await api<{ task_types: TaskType[] }>("task-types")).task_types);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
  }, [load]);

  async function update(slug: string, change: { model?: string; name?: string }) {
    setSaving(slug);
    setNotice(null);
    try {
      const row = await api<TaskType>(`task-types/${encodeURIComponent(slug)}`, { method: "PATCH", body: JSON.stringify(change) });
      setTypes((prev) => prev?.map((t) => (t.slug === slug ? row : t)) ?? null);
      setNotice(change.model ? `${row.name} now goes to ${modelName(row.model)}.` : `Renamed to ${row.name}.`);
      setEditing(null);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(null);
    }
  }

  const sorted = types ? [...types].sort((a, b) => ROUTING_MODELS.indexOf(b.model as never) - ROUTING_MODELS.indexOf(a.model as never) || a.name.localeCompare(b.name)) : [];

  return (
    <Card title="Task types" action={notice && <span className="text-xs text-ink-2" role="status">{notice}</span>}>
      {error && <ErrorNote message={error} onRetry={load} />}
      {!types && !error && <Loading />}
      {types && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs text-ink-3">
                <th className="px-2 py-2 font-medium">Task type</th>
                <th className="px-2 py-2 font-medium">What it covers</th>
                <th className="px-2 py-2 font-medium">Goes to</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((t) => (
                <tr key={t.slug} className="border-b border-line/50 align-top last:border-0">
                  <td className="px-2 py-3">
                    {editing?.slug === t.slug ? (
                      <form
                        className="flex gap-2"
                        onSubmit={(e) => {
                          e.preventDefault();
                          if (editing.name.trim()) update(t.slug, { name: editing.name.trim() });
                        }}
                      >
                        <input aria-label="New name" className={`${inputClass} !py-1`} value={editing.name} onChange={(e) => setEditing({ slug: t.slug, name: e.target.value })} autoFocus />
                        <Button type="submit" className="!px-3 !py-1 text-xs" disabled={saving === t.slug}>Save</Button>
                        <Button type="button" variant="ghost" className="!px-3 !py-1 text-xs" onClick={() => setEditing(null)}>Cancel</Button>
                      </form>
                    ) : (
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-ink">{t.name}</span>
                        {t.source === "discovered" && <Pill tone="accent" title={`Found by Haiku ${timeAgo(t.created_at)}`}>New, found automatically</Pill>}
                        <button onClick={() => setEditing({ slug: t.slug, name: t.name })} className="text-xs text-ink-3 hover:text-accent">
                          Rename
                        </button>
                      </div>
                    )}
                  </td>
                  <td className="max-w-md px-2 py-3 text-xs text-ink-2">{t.description}</td>
                  <td className="px-2 py-3">
                    <select
                      aria-label={`Model for ${t.name}`}
                      value={t.model}
                      disabled={saving === t.slug}
                      onChange={(e) => update(t.slug, { model: e.target.value })}
                      className={`${inputClass} !w-auto !py-1.5`}
                    >
                      {ROUTING_MODELS.map((m) => (
                        <option key={m} value={m}>
                          {modelName(m)} ({TIER_NOTE[m]})
                        </option>
                      ))}
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

// ----- per-project lock --------------------------------------------------------

function ProjectLocks() {
  const [projects, setProjects] = useState<string[] | null>(null);
  const [locks, setLocks] = useState<Record<string, Lock>>({});
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const since = new Date(Date.now() - 90 * 86400_000).toISOString();
      const [summary, keys] = await Promise.all([
        api<Summary>(`usage/summary?group_by=project&since=${encodeURIComponent(since)}`),
        api<{ keys: ApiKey[] }>("keys"),
      ]);
      const names = [...new Set([...summary.groups.map((g) => String(g.group ?? "")), ...keys.keys.map((k) => k.project)])].filter(Boolean).sort();
      const lockList = await Promise.all(names.map((p) => api<Lock>(`projects/${encodeURIComponent(p)}/lock`)));
      setLocks(Object.fromEntries(lockList.map((l) => [l.project, l])));
      setProjects(names);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
  }, [load]);

  return (
    <Card title="Lock a project to one model">
      <p className="mb-4 text-sm text-ink-2">
        A locked project sends every request to one model and skips automatic routing. This is not recommended, because simple tasks stop going to cheaper models.
      </p>
      {error && <ErrorNote message={error} onRetry={load} />}
      {!projects && !error && <Loading />}
      {projects && projects.length === 0 && <Empty>No projects yet. Create an API key for a project first.</Empty>}
      {projects && projects.length > 0 && (
        <ul className="divide-y divide-line/60">
          {projects.map((p) => (
            <ProjectLockRow key={p} project={p} lock={locks[p]} onChange={(l) => setLocks((prev) => ({ ...prev, [p]: l }))} />
          ))}
        </ul>
      )}
    </Card>
  );
}

function ProjectLockRow({ project, lock, onChange }: { project: string; lock?: Lock; onChange: (l: Lock) => void }) {
  const enabled = !!lock?.lock_enabled;
  const [model, setModel] = useState<string>(lock?.locked_model ?? "claude-sonnet-5-5");
  const [confirm, setConfirm] = useState<LockEstimate | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function askToLock() {
    setBusy(true);
    setMessage(null);
    try {
      setConfirm(await api<LockEstimate>(`projects/${encodeURIComponent(project)}/lock/estimate?model=${model}`));
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function save(enable: boolean) {
    setBusy(true);
    setMessage(null);
    try {
      const result = await api<Lock>(`projects/${encodeURIComponent(project)}/lock`, {
        method: "PUT",
        body: JSON.stringify({ enabled: enable, model: enable ? model : null }),
      });
      onChange(result);
      setConfirm(null);
      setMessage(enable ? `Locked to ${modelName(model)}.` : "Unlocked. Automatic routing is back on.");
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="py-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="font-medium text-ink">{project}</div>
          <div className="mt-0.5 text-xs text-ink-2">
            {enabled ? (
              <span className="flex items-center gap-1.5">
                <span className="text-warn">⚠ Locked to</span> <ModelBadge model={lock?.locked_model} />
              </span>
            ) : (
              "Automatic routing"
            )}
          </div>
        </div>
        <div className="flex items-center gap-3">
          {!enabled && (
            <select aria-label={`Model to lock ${project} to`} value={model} onChange={(e) => { setModel(e.target.value); setConfirm(null); }} className={`${inputClass} !w-auto !py-1.5`}>
              {ROUTING_MODELS.map((m) => (
                <option key={m} value={m}>{modelName(m)}</option>
              ))}
            </select>
          )}
          <Toggle
            checked={enabled}
            disabled={busy}
            label={`Lock ${project} to one model`}
            onChange={(next) => (next ? askToLock() : save(false))}
          />
        </div>
      </div>

      {confirm && (
        <div role="alertdialog" aria-label="Confirm lock" className="mt-3 rounded-xl border border-warn/50 bg-warn/10 p-4 text-sm">
          <p className="font-medium text-warn">⚠ Not recommended</p>
          <p className="mt-1 text-ink">{confirm.warning}</p>
          <p className="mt-2 text-ink-2">
            Last 30 days for {project}: <Money usd={confirm.estimated_30d_cost_now_usd} className="text-ink" /> with routing, versus about{" "}
            <Money usd={confirm.estimated_30d_cost_locked_usd} className="text-ink" /> if every request had gone to {modelName(confirm.model)}.
          </p>
          <div className="mt-3 flex gap-2">
            <Button variant="danger" disabled={busy} onClick={() => save(true)}>Lock anyway</Button>
            <Button variant="ghost" onClick={() => setConfirm(null)}>Keep automatic routing</Button>
          </div>
        </div>
      )}
      {message && <p className="mt-2 text-xs text-ink-2" role="status">{message}</p>}
    </li>
  );
}

function Toggle({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative h-6 w-11 rounded-full transition disabled:opacity-50 ${checked ? "glow-gradient" : "bg-surface-3"}`}
    >
      <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${checked ? "left-[22px]" : "left-0.5"}`} />
    </button>
  );
}
