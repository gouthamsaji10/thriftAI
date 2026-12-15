"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { api, type RequestRow, type RouterEvent } from "@/lib/api";
import { clockTime, compact, modelName, taskLabel, timeAgo } from "@/lib/format";
import { Money, useFx } from "@/components/fx";
import { Card, Empty, ModelBadge, PageHeader, Pill, Segmented } from "@/components/ui";

const MAX_ROWS = 300;
const COSTLY_AUD = 0.5;

type Status = "connecting" | "live" | "reconnecting";
type Filter = "all" | "highlights";

const METHOD_LABELS: Record<string, string> = {
  rules: "Detected",
  "rules+tag": "Detected, tag agrees",
  tag: "Feature tag",
  haiku: "Haiku check",
  conversation: "Same conversation",
  lock: "Project lock",
  fallback: "Fallback",
  off: "Routing off",
  escalated: "Retried on a bigger model",
};

type Flag = { label: string; tone: "accent" | "warn" | "bad" | "good"; why: string };

function flagsFor(r: RequestRow, rate: number): Flag[] {
  const flags: Flag[] = [];
  if (r.status_code >= 400) flags.push({ label: `Error ${r.status_code}`, tone: "bad", why: r.error_type ?? "The request failed" });
  if (r.escalated_from_model) flags.push({ label: "Retried on a bigger model", tone: "warn", why: `${modelName(r.escalated_from_model)} gave a poor answer, so it was retried` });
  if (r.tag_mismatch) flags.push({ label: "Tag mismatch", tone: "warn", why: "The feature tag and the detected task disagreed, so Haiku double-checked" });
  if (r.routing_method === "lock") flags.push({ label: "Locked model", tone: "accent", why: "This project is locked to one model" });
  if (r.cost_usd && Number(r.cost_usd) * rate >= COSTLY_AUD) flags.push({ label: "Costly", tone: "accent", why: `Over A$${COSTLY_AUD.toFixed(2)} for one request` });
  return flags;
}

export default function LivePage() {
  const { rate } = useFx();
  const [rows, setRows] = useState<RequestRow[]>([]);
  const [events, setEvents] = useState<RouterEvent[]>([]);
  const [status, setStatus] = useState<Status>("connecting");
  const [paused, setPaused] = useState(false);
  const [filter, setFilter] = useState<Filter>("all");
  const [buffered, setBuffered] = useState(0);
  const pausedRef = useRef(false);
  const buffer = useRef<RequestRow[]>([]);
  const [, tick] = useState(0);

  useEffect(() => {
    pausedRef.current = paused;
    if (!paused && buffer.current.length) {
      const pending = buffer.current;
      buffer.current = [];
      setRows((prev) => merge(prev, pending));
      setBuffered(0);
    }
  }, [paused]);

  useEffect(() => {
    const source = new EventSource("/api/thrift/live");
    source.onopen = () => setStatus("live");
    source.onerror = () => setStatus("reconnecting");
    source.addEventListener("request", (e) => {
      const row = JSON.parse((e as MessageEvent).data) as RequestRow;
      if (pausedRef.current) {
        buffer.current.push(row);
        setBuffered(buffer.current.length);
      } else {
        setRows((prev) => merge(prev, [row]));
      }
    });
    source.addEventListener("event", (e) => {
      const ev = JSON.parse((e as MessageEvent).data) as RouterEvent;
      setEvents((prev) => (prev.some((p) => p.id === ev.id) ? prev : [ev, ...prev].slice(0, 50)));
    });
    // Recent history, so the page isn't empty when it opens.
    api<{ requests: RequestRow[] }>("requests?limit=100").then((r) => setRows((prev) => merge(prev, r.requests))).catch(() => {});
    api<{ events: RouterEvent[] }>("events?limit=20")
      .then((r) => setEvents((prev) => dedupeEvents([...prev, ...r.events])))
      .catch(() => {});
    const timer = setInterval(() => tick((n) => n + 1), 15000);
    return () => {
      source.close();
      clearInterval(timer);
    };
  }, []);

  const routerChecks = useMemo(() => {
    const map = new Map<string, RequestRow>();
    for (const r of rows) if (r.kind === "router" && r.parent_request_id) map.set(r.parent_request_id, r);
    return map;
  }, [rows]);

  const appRows = rows.filter((r) => r.kind === "app");
  const visible = filter === "all" ? appRows : appRows.filter((r) => flagsFor(r, rate).length > 0);
  const highlightRows = appRows.filter((r) => flagsFor(r, rate).length > 0).slice(0, 8);

  return (
    <>
      <PageHeader
        title="Live feed"
        subtitle={<span>Every request through Thrift AI, as it happens: the task it found and the model it picked.</span>}
      >
        <StatusDot status={paused ? "paused" : status} />
        <Segmented
          label="Show"
          value={filter}
          onChange={setFilter}
          options={[
            { value: "all", label: "All requests" },
            { value: "highlights", label: "Highlights only" },
          ]}
        />
        <button
          onClick={() => setPaused((p) => !p)}
          className="rounded-full border border-line bg-surface-2 px-4 py-1.5 text-sm text-ink hover:bg-surface-3"
        >
          {paused ? `Resume${buffered ? ` (${buffered} new)` : ""}` : "Pause"}
        </button>
      </PageHeader>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[1fr_18rem]">
        <Card className="min-w-0 !p-0">
          {visible.length === 0 ? (
            <Empty>{filter === "all" ? "Waiting for requests… Send one through the proxy and it appears here." : "No highlights yet."}</Empty>
          ) : (
            <div className="max-h-[78vh] overflow-auto">
              <table className="w-full text-sm">
                <thead className="sticky top-0 z-10 bg-surface">
                  <tr className="border-b border-line text-left text-xs text-ink-3">
                    <th className="px-4 py-3 font-medium">Time</th>
                    <th className="px-3 py-3 font-medium whitespace-nowrap">Project · team · user</th>
                    <th className="px-3 py-3 font-medium">Task</th>
                    <th className="px-3 py-3 font-medium">Model</th>
                    <th className="px-3 py-3 text-right font-medium whitespace-nowrap">Tokens in / out</th>
                    <th className="px-4 py-3 text-right font-medium">Cost</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((r) => (
                    <FeedRow key={r.id} row={r} check={routerChecks.get(r.id)} flags={flagsFor(r, rate)} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <div className="space-y-6">
          <Card title="Router updates">
            {events.length === 0 ? (
              <Empty>New task types, model changes, key changes and budget alerts show up here.</Empty>
            ) : (
              <ul className="space-y-3">
                {events.slice(0, 12).map((e) => (
                  <li key={e.id} className="rounded-xl border border-line/70 bg-surface-2 px-3 py-2">
                    <div className="flex items-center justify-between gap-2">
                      <Pill tone={e.kind === "new_task_type" ? "accent" : e.kind === "escalation" || e.kind === "budget_alert" ? "warn" : "neutral"}>{eventLabel(e.kind)}</Pill>
                      <span className="text-[11px] text-ink-3">{timeAgo(e.created_at)}</span>
                    </div>
                    <p className="mt-1.5 text-xs text-ink">{e.message}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card title="Recent highlights">
            {highlightRows.length === 0 ? (
              <Empty>Errors, retries, tag mismatches and costly requests show up here.</Empty>
            ) : (
              <ul className="space-y-2">
                {highlightRows.map((r) => (
                  <li key={r.id} className="text-xs">
                    <div className="flex flex-wrap gap-1">
                      {flagsFor(r, rate).map((f) => (
                        <Pill key={f.label} tone={f.tone} title={f.why}>{f.label}</Pill>
                      ))}
                    </div>
                    <div className="mt-1 text-ink-2">
                      {taskLabel(r.task_type)} · {modelName(r.model)} · {r.project} · {timeAgo(r.created_at)}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>
    </>
  );
}

function FeedRow({ row: r, check, flags }: { row: RequestRow; check?: RequestRow; flags: Flag[] }) {
  const moved = r.requested_model && r.model && r.requested_model !== r.model;
  return (
    <tr className={`border-b border-line/50 align-top last:border-0 hover:bg-surface-2 ${flags.some((f) => f.tone === "bad") ? "bg-bad/5" : ""}`}>
      <td className="px-4 py-3 whitespace-nowrap text-ink-2 tabular" title={r.created_at ?? ""}>{clockTime(r.created_at)}</td>
      <td className="px-3 py-3">
        <div className="whitespace-nowrap text-ink">{r.project}</div>
        <div className="whitespace-nowrap text-xs text-ink-3">{[r.team, r.user].filter(Boolean).join(" · ")}</div>
      </td>
      <td className="min-w-44 px-3 py-3">
        <div className="font-medium text-ink">{taskLabel(r.task_type)}</div>
        <div className="text-xs text-ink-3" title={r.routing_reason ?? ""}>
          {METHOD_LABELS[r.routing_method ?? ""] ?? r.routing_method ?? ""}
          {r.feature ? ` · tag: ${r.feature}` : ""}
        </div>
        {flags.length > 0 && (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {flags.map((f) => (
              <Pill key={f.label} tone={f.tone} title={f.why}>{f.label}</Pill>
            ))}
          </div>
        )}
      </td>
      <td className="px-3 py-3">
        <ModelBadge model={r.model} />
        {moved && <div className="whitespace-nowrap text-xs text-ink-3">asked for {modelName(r.requested_model)}</div>}
      </td>
      <td className="px-3 py-3 text-right whitespace-nowrap text-ink-2 tabular">
        {compact(r.input_tokens)} / {compact(r.output_tokens)}
      </td>
      <td className="px-4 py-3 text-right whitespace-nowrap">
        <Money usd={r.cost_usd} className="text-ink" stacked />
        {r.baseline_cost_usd && r.cost_usd && Number(r.baseline_cost_usd) > Number(r.cost_usd) && (
          <div className="text-xs text-good">
            saved <Money usd={Number(r.baseline_cost_usd) - Number(r.cost_usd)} hideUsd />
          </div>
        )}
        {check && (
          <div className="text-xs text-ink-3" title="The router's own Haiku check for this request">
            + check <Money usd={check.cost_usd} hideUsd />
          </div>
        )}
      </td>
    </tr>
  );
}

function StatusDot({ status }: { status: Status | "paused" }) {
  const map = {
    connecting: ["bg-warn", "Connecting"],
    live: ["bg-good animate-pulse", "Live"],
    reconnecting: ["bg-bad", "Reconnecting"],
    paused: ["bg-ink-3", "Paused"],
  } as const;
  const [dot, text] = map[status];
  return (
    <span className="inline-flex items-center gap-2 rounded-full border border-line bg-surface px-3 py-1.5 text-xs text-ink-2" role="status">
      <span className={`h-2 w-2 rounded-full ${dot}`} aria-hidden />
      {text}
    </span>
  );
}

function eventLabel(kind: string): string {
  return (
    {
      new_task_type: "New task type",
      task_type_changed: "Task type changed",
      lock_changed: "Lock changed",
      escalation: "Retried",
      key_created: "Key created",
      key_revoked: "Key revoked",
      budget_alert: "Budget alert",
      budget_changed: "Budget changed",
    }[kind] ?? kind.replace(/_/g, " ")
  );
}

function merge(prev: RequestRow[], incoming: RequestRow[]): RequestRow[] {
  const byId = new Map(prev.map((r) => [r.id, r]));
  for (const r of incoming) byId.set(r.id, r);
  return [...byId.values()]
    .sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""))
    .slice(0, MAX_ROWS);
}

function dedupeEvents(list: RouterEvent[]): RouterEvent[] {
  const byId = new Map(list.map((e) => [e.id, e]));
  return [...byId.values()].sort((a, b) => b.id - a.id).slice(0, 50);
}
