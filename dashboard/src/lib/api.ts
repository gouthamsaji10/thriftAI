"use client";

// Calls the Thrift AI backend through the dashboard's own /api/thrift pass-through,
// which adds the admin token on the server.

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/thrift/${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (response.status === 401) {
    // A full page load on purpose: it drops all client state when the session changes.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.href = "/login";
    throw new ApiError(401, "Please log in.");
  }
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") message = body.detail;
    } catch {
      // keep the generic message
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

// ----- response types ------------------------------------------------------

export type SummaryGroup = {
  group: string | number | null;
  requests: number;
  router_checks: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: string;
  baseline_cost_usd: string;
  savings_usd: string;
  router_overhead_usd: string;
  unpriced_requests: number;
};

export type Summary = {
  group_by: string;
  total_cost_usd: string;
  total_baseline_cost_usd: string;
  total_savings_usd: string;
  groups: SummaryGroup[];
};

export type TimeseriesPoint = {
  start: string;
  cost_usd: string;
  baseline_cost_usd: string;
  savings_usd: string;
  requests: number;
  split?: Record<string, string>;
};

export type Timeseries = { bucket: string; tz: string; points: TimeseriesPoint[] };

export type RequestRow = {
  id: string;
  created_at: string | null;
  project: string | null;
  team: string | null;
  user: string | null;
  feature: string | null;
  requested_model: string | null;
  model: string | null;
  stream: boolean;
  status_code: number;
  stop_reason: string | null;
  error_type: string | null;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: string | null;
  baseline_cost_usd: string | null;
  kind: "app" | "router";
  parent_request_id: string | null;
  task_type: string | null;
  routing_method: string | null;
  routing_reason: string | null;
  tag_mismatch: boolean;
  escalated_from_model: string | null;
};

export type RouterEvent = {
  id: number;
  created_at: string | null;
  kind: string;
  project: string | null;
  message: string;
  details: Record<string, unknown>;
};

export type TaskType = {
  slug: string;
  name: string;
  description: string;
  model: string;
  source: "builtin" | "discovered";
  keywords: string[];
  created_at: string | null;
};

export type Lock = {
  project: string;
  lock_enabled: boolean;
  locked_model: string | null;
  warning: string | null;
  estimated_30d_cost_now_usd: string | null;
  estimated_30d_cost_locked_usd: string | null;
};

export type ApiKey = {
  id: number;
  name: string;
  prefix: string;
  project: string;
  team: string;
  created_at: string | null;
  revoked_at: string | null;
  active: boolean;
  key?: string;
};

export type Fx = { usd_to_aud: string; as_of: string | null; source: "ecb" | "fallback" };

export type LockEstimate = {
  project: string;
  model: string;
  warning: string;
  estimated_30d_cost_now_usd: string;
  estimated_30d_cost_locked_usd: string;
};

// ----- budgets and alerts ---------------------------------------------------

export type BudgetAction = "warn" | "downgrade" | "block";

export type Budget = {
  id: number;
  scope: "team" | "project";
  target: string;
  period: "monthly";
  limit_aud: string;
  thresholds: number[];
  action: BudgetAction;
  emails: string[];
  slack_channels: string[];
  teams_channels: string[];
  enabled: boolean;
  created_by: string | null;
  updated_by: string | null;
  created_at: string | null;
  updated_at: string | null;
  status: {
    period_start: string;
    resets_on: string;
    spend_usd: string;
    spend_aud: string;
    percent: number;
    over: boolean;
    action_active: boolean;
  };
};

export type BudgetActionInfo = {
  value: BudgetAction;
  label: string;
  summary: string;
  recommended: boolean;
  warning: string | null;
};

export type BudgetOptions = {
  scopes: ("team" | "project")[];
  periods: "monthly"[];
  thresholds: number[];
  default_thresholds: number[];
  actions: BudgetActionInfo[];
  default_action: BudgetAction;
  teams: string[];
  projects: string[];
  timezone: string;
  default_emails: string[];
  channels: {
    email: { resend: boolean; from: string; test_inbox: boolean };
    slack: string[];
    teams: string[];
  };
};

export type BudgetAlert = {
  id: number;
  budget_id: number;
  scope: "team" | "project";
  target: string;
  threshold: number;
  period_start: string;
  spend_aud: string;
  limit_aud: string;
  deliveries: Record<string, string>;
  created_at: string | null;
};
