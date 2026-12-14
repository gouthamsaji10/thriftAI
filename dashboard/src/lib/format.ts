// Display helpers. Costs arrive from the API as USD strings and are shown in AUD first.

export const MODEL_NAMES: Record<string, string> = {
  "claude-opus-5-5": "Opus",
  "claude-sonnet-5-5": "Sonnet",
  "claude-haiku-5-5": "Haiku",
};

export const ROUTING_MODELS = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"] as const;

export function modelName(model: string | null | undefined): string {
  if (!model) return "Unknown";
  return MODEL_NAMES[model] ?? model.replace(/^claude-/, "");
}

/** Fixed colour per model, so a model keeps its colour on every chart. */
export function modelColor(model: string | null | undefined): string {
  switch (model) {
    case "claude-opus-5-5":
      return "var(--series-1)";
    case "claude-sonnet-5-5":
      return "var(--series-2)";
    case "claude-haiku-5-5":
      return "var(--series-3)";
    default:
      return "var(--series-4)";
  }
}

function decimalsFor(value: number): number {
  const abs = Math.abs(value);
  if (abs === 0) return 2;
  if (abs < 0.01) return 4;
  if (abs < 1) return 3;
  return 2;
}

export function money(value: number, currency: "AUD" | "USD"): string {
  const symbol = currency === "AUD" ? "A$" : "US$";
  const sign = value < 0 ? "-" : "";
  const abs = Math.abs(value);
  // Tiny amounts (single cheap requests) keep two significant digits instead of rounding to zero.
  const body =
    abs > 0 && abs < 0.01
      ? abs.toLocaleString("en-AU", { maximumSignificantDigits: 2 })
      : abs.toLocaleString("en-AU", { minimumFractionDigits: decimalsFor(value), maximumFractionDigits: decimalsFor(value) });
  return `${sign}${symbol}${body}`;
}

export function compact(n: number): string {
  return n.toLocaleString("en-AU", { notation: n >= 10_000 ? "compact" : "standard", maximumFractionDigits: 1 });
}

export function timeAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "";
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return new Date(iso).toLocaleDateString("en-AU", { day: "numeric", month: "short" });
}

export function clockTime(iso: string | null | undefined): string {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString("en-AU", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function taskLabel(slug: string | null | undefined): string {
  if (!slug) return "Not classified";
  return slug.replace(/-/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export function localTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}
