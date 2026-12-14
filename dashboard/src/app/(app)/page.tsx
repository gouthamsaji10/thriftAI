"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { api, type RouterEvent, type Summary, type Timeseries } from "@/lib/api";
import { compact, localTimeZone, modelColor, modelName, taskLabel, timeAgo } from "@/lib/format";
import { BarList, LineChart } from "@/components/charts";
import { FxNote, Money } from "@/components/fx";
import { Card, Empty, ErrorNote, Loading, PageHeader, PERIOD_OPTIONS, type Period, Segmented, StatTile, sinceFor } from "@/components/ui";

type Data = { byModel: Summary; byTask: Summary; series: Timeseries; events: RouterEvent[] };

export default function OverviewPage() {
  const [period, setPeriod] = useState<Period>("30");
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    const since = encodeURIComponent(sinceFor(period));
    const tz = encodeURIComponent(localTimeZone());
    try {
      const [byModel, byTask, series, events] = await Promise.all([
        api<Summary>(`usage/summary?group_by=model&since=${since}`),
        api<Summary>(`usage/summary?group_by=task_type&since=${since}`),
        api<Timeseries>(`usage/timeseries?bucket=day&since=${since}&tz=${tz}`),
        api<{ events: RouterEvent[] }>("events?limit=6"),
      ]);
      setData({ byModel, byTask, series, events: events.events });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [period]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
  }, [load]);

  const requests = data?.byModel.groups.reduce((n, g) => n + g.requests, 0) ?? 0;
  const routerChecks = data?.byModel.groups.reduce((n, g) => n + g.router_checks, 0) ?? 0;
  const overhead = data?.byModel.groups.reduce((n, g) => n + Number(g.router_overhead_usd), 0) ?? 0;
  const spend = Number(data?.byModel.total_cost_usd ?? 0);
  const baseline = Number(data?.byModel.total_baseline_cost_usd ?? 0);
  const saved = Number(data?.byModel.total_savings_usd ?? 0);
  const savedPct = baseline > 0 ? (saved / baseline) * 100 : 0;

  return (
    <>
      <PageHeader title="Overview" subtitle={<FxNote />}>
        <Segmented label="Time period" value={period} options={PERIOD_OPTIONS} onChange={setPeriod} />
      </PageHeader>

      {error && <div className="mb-6"><ErrorNote message={error} onRetry={load} /></div>}
      {!data && !error && <Loading />}

      {data && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatTile label="Spend" value={<Money usd={spend} hideUsd />} sub={<>US${spend.toFixed(2)} · last {period} days</>} />
            <StatTile
              highlight
              label={saved >= 0 ? "Saved by routing" : "Extra cost from routing"}
              value={<Money usd={Math.abs(saved)} hideUsd />}
              sub={baseline > 0 ? `${Math.abs(savedPct).toFixed(1)}% ${saved >= 0 ? "less" : "more"} than without Thrift AI` : "No traffic yet"}
            />
            <StatTile label="Requests" value={compact(requests)} sub={`${compact(routerChecks)} extra Haiku checks by the router`} />
            <StatTile label="Router overhead" value={<Money usd={overhead} hideUsd />} sub="Cost of the router's own Haiku checks" />
          </div>

          <Card title="Daily spend, with and without Thrift AI">
            {data.series.points.length === 0 ? (
              <Empty>No requests in this period yet.</Empty>
            ) : (
              <LineChart
                labels={data.series.points.map((p) => p.start)}
                formatLabel={(l) => new Date(l).toLocaleDateString("en-AU", { day: "numeric", month: "short" })}
                series={[
                  { key: "actual", label: "Actual spend", color: "var(--accent)", values: data.series.points.map((p) => Number(p.cost_usd)) },
                  { key: "baseline", label: "Without Thrift AI", color: "var(--text-2)", dashed: true, values: data.series.points.map((p) => Number(p.baseline_cost_usd)) },
                ]}
                extraTooltip={(i) => (
                  <div className="mt-1 border-t border-line pt-1 text-ink-3">{data.series.points[i].requests} requests</div>
                )}
              />
            )}
          </Card>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card title="Spend by model" action={<Link href="/breakdown?by=model" className="text-xs text-accent hover:underline">Details</Link>}>
              <BarList
                rows={data.byModel.groups.map((g) => ({
                  key: String(g.group),
                  label: modelName(g.group as string),
                  usd: Number(g.cost_usd),
                  color: modelColor(g.group as string),
                  detail: <>{g.requests} requests · {compact(g.input_tokens)} in / {compact(g.output_tokens)} out tokens</>,
                }))}
              />
            </Card>
            <Card title="Spend by task type" action={<Link href="/breakdown?by=task_type" className="text-xs text-accent hover:underline">Details</Link>}>
              <BarList
                rows={data.byTask.groups
                  .filter((g) => g.requests > 0)
                  .slice(0, 8)
                  .map((g) => ({
                    key: String(g.group),
                    label: taskLabel(g.group as string | null),
                    usd: Number(g.cost_usd),
                    detail: (
                      <>
                        {g.requests} requests · saved <Money usd={g.savings_usd} />
                      </>
                    ),
                  }))}
              />
            </Card>
          </div>

          <Card title="Recent highlights" action={<Link href="/live" className="text-xs text-accent hover:underline">Open live feed</Link>}>
            {data.events.length === 0 ? (
              <Empty>Nothing notable yet. New task types, model changes and retries show up here.</Empty>
            ) : (
              <ul className="divide-y divide-line/60">
                {data.events.map((e) => (
                  <li key={e.id} className="flex items-start justify-between gap-4 py-2.5 text-sm">
                    <span className="text-ink">{e.message}</span>
                    <span className="shrink-0 text-xs text-ink-3">{timeAgo(e.created_at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </>
  );
}
