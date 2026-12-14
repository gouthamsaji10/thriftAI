"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { api, type ApiKey, type Summary } from "@/lib/api";
import { compact, modelColor, modelName, taskLabel } from "@/lib/format";
import { BarList, DataTable } from "@/components/charts";
import { FxNote, Money } from "@/components/fx";
import { Card, Empty, ErrorNote, Loading, PageHeader, PERIOD_OPTIONS, type Period, Segmented, sinceFor } from "@/components/ui";

const DIMENSIONS = [
  { value: "project", label: "Project" },
  { value: "team", label: "Team" },
  { value: "user", label: "User" },
  { value: "feature", label: "Feature" },
  { value: "model", label: "Model" },
  { value: "task_type", label: "Task type" },
  { value: "api_key", label: "API key" },
] as const;
type Dimension = (typeof DIMENSIONS)[number]["value"];

export default function BreakdownPage() {
  return (
    <Suspense fallback={<Loading />}>
      <Breakdown />
    </Suspense>
  );
}

function Breakdown() {
  const router = useRouter();
  const params = useSearchParams();
  const by = (DIMENSIONS.some((d) => d.value === params.get("by")) ? params.get("by") : "project") as Dimension;
  const [period, setPeriod] = useState<Period>("30");
  const [summary, setSummary] = useState<Summary | null>(null);
  const [keyNames, setKeyNames] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    setSummary(null);
    try {
      const since = encodeURIComponent(sinceFor(period));
      const [s, keys] = await Promise.all([
        api<Summary>(`usage/summary?group_by=${by}&since=${since}`),
        by === "api_key" ? api<{ keys: ApiKey[] }>("keys") : Promise.resolve({ keys: [] as ApiKey[] }),
      ]);
      setKeyNames(Object.fromEntries(keys.keys.map((k) => [String(k.id), `${k.name} (${k.prefix}…)`])));
      setSummary(s);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [by, period]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
  }, [load]);

  function label(group: string | number | null): string {
    if (group === null || group === "") return by === "feature" ? "(no tag)" : by === "user" ? "(not set)" : "(none)";
    if (by === "model") return modelName(String(group));
    if (by === "task_type") return taskLabel(String(group));
    if (by === "api_key") return keyNames[String(group)] ?? `Key #${group}`;
    return String(group);
  }

  const groups = summary?.groups ?? [];

  return (
    <>
      <PageHeader title="Breakdown" subtitle={<FxNote />}>
        <Segmented label="Time period" value={period} options={PERIOD_OPTIONS} onChange={setPeriod} />
      </PageHeader>

      <div className="mb-6 flex flex-wrap gap-2" role="tablist" aria-label="Break spend down by">
        {DIMENSIONS.map((d) => (
          <button
            key={d.value}
            role="tab"
            aria-selected={d.value === by}
            onClick={() => router.replace(`/breakdown?by=${d.value}`)}
            className={`rounded-full border px-3.5 py-1.5 text-sm transition ${
              d.value === by ? "border-transparent glow-gradient text-white" : "border-line bg-surface text-ink-2 hover:text-ink"
            }`}
          >
            {d.label}
          </button>
        ))}
      </div>

      {error && <ErrorNote message={error} onRetry={load} />}
      {!summary && !error && <Loading />}

      {summary && (
        <div className="space-y-6">
          <Card
            title={`Spend by ${DIMENSIONS.find((d) => d.value === by)?.label.toLowerCase()}`}
            action={
              <span className="text-xs text-ink-2">
                Total <Money usd={summary.total_cost_usd} className="text-ink" />
              </span>
            }
          >
            <BarList
              emptyText="No requests in this period yet."
              rows={groups.slice(0, 15).map((g) => ({
                key: String(g.group),
                label: label(g.group),
                usd: Number(g.cost_usd),
                color: by === "model" ? modelColor(String(g.group)) : undefined,
                detail: (
                  <>
                    {g.requests} requests · saved <Money usd={g.savings_usd} />
                  </>
                ),
              }))}
            />
            {groups.length > 15 && <p className="mt-3 text-xs text-ink-3">Showing the top 15. The table below has all {groups.length}.</p>}
          </Card>

          <Card title="All figures">
            {groups.length === 0 ? (
              <Empty>No requests in this period yet.</Empty>
            ) : (
              <DataTable
                headers={["Name", "Requests", "Tokens in / out", "Spend", "Without Thrift AI", "Saved", "Router checks"]}
                rows={groups.map((g) => [
                  <span key="n" className="text-ink">{label(g.group)}</span>,
                  compact(g.requests),
                  `${compact(g.input_tokens)} / ${compact(g.output_tokens)}`,
                  <Money key="c" usd={g.cost_usd} />,
                  <Money key="b" usd={g.baseline_cost_usd} />,
                  <Money key="s" usd={g.savings_usd} className={Number(g.savings_usd) < 0 ? "text-bad" : "text-good"} />,
                  <span key="o" title="Number of Haiku checks and their cost">
                    {g.router_checks} · <Money usd={g.router_overhead_usd} hideUsd />
                  </span>,
                ])}
              />
            )}
            <p className="mt-3 text-xs text-ink-3">
              &quot;Without Thrift AI&quot; is what the same requests would have cost on the models your apps asked for. Spend includes the router&apos;s own Haiku checks.
            </p>
          </Card>
        </div>
      )}
    </>
  );
}
