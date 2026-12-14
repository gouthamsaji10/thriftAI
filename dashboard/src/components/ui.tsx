"use client";

import { modelColor, modelName } from "@/lib/format";

export function PageHeader({ title, subtitle, children }: { title: string; subtitle?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <div className="mt-1 text-sm text-ink-2">{subtitle}</div>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </div>
  );
}

export function Card({ title, action, children, className = "" }: { title?: React.ReactNode; action?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={`rounded-2xl border border-line bg-surface p-5 ${className}`}>
      {(title || action) && (
        <div className="mb-4 flex items-center justify-between gap-3">
          {title && <h2 className="text-sm font-semibold text-ink">{title}</h2>}
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

export function StatTile({ label, value, sub, highlight = false }: { label: string; value: React.ReactNode; sub?: React.ReactNode; highlight?: boolean }) {
  return (
    <div className={`rounded-2xl p-5 ${highlight ? "glow-gradient text-white shadow-[0_0_40px_-12px_#ff2db4]" : "border border-line bg-surface"}`}>
      <div className={`text-xs font-medium uppercase tracking-wide ${highlight ? "text-white/80" : "text-ink-3"}`}>{label}</div>
      <div className="mt-2 text-2xl font-semibold tabular">{value}</div>
      {sub && <div className={`mt-1 text-xs ${highlight ? "text-white/85" : "text-ink-2"}`}>{sub}</div>}
    </div>
  );
}

export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-full border border-line bg-surface p-1">
      {options.map((o) => (
        <button
          key={o.value}
          role="radio"
          aria-checked={o.value === value}
          onClick={() => onChange(o.value)}
          className={`rounded-full px-3 py-1 text-xs font-medium transition ${
            o.value === value ? "glow-gradient text-white" : "text-ink-2 hover:text-ink"
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function ModelBadge({ model }: { model: string | null | undefined }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-ink">
      <span className="inline-block h-2 w-2 rounded-full" style={{ background: modelColor(model) }} aria-hidden />
      {modelName(model)}
    </span>
  );
}

export function Pill({ tone = "neutral", children, title }: { tone?: "neutral" | "accent" | "good" | "warn" | "bad"; children: React.ReactNode; title?: string }) {
  const tones = {
    neutral: "bg-surface-3 text-ink-2",
    accent: "bg-accent/15 text-accent",
    good: "bg-good/15 text-good",
    warn: "bg-warn/15 text-warn",
    bad: "bg-bad/15 text-bad",
  } as const;
  return (
    <span title={title} className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium whitespace-nowrap ${tones[tone]}`}>
      {children}
    </span>
  );
}

export function ErrorNote({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="rounded-xl border border-bad/40 bg-bad/10 px-4 py-3 text-sm text-ink">
      <span className="font-medium text-bad">⚠ Couldn&apos;t load data.</span> {message}
      {onRetry && (
        <button onClick={onRetry} className="ml-3 underline decoration-accent underline-offset-2 hover:text-accent">
          Try again
        </button>
      )}
    </div>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return <div className="animate-pulse py-8 text-center text-sm text-ink-3">{label}</div>;
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <div className="py-8 text-center text-sm text-ink-3">{children}</div>;
}

export function Button({
  children,
  variant = "primary",
  className = "",
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "ghost" | "danger" }) {
  const styles = {
    primary: "glow-gradient text-white hover:brightness-110",
    ghost: "border border-line bg-surface-2 text-ink hover:bg-surface-3",
    danger: "border border-bad/50 bg-bad/15 text-bad hover:bg-bad/25",
  } as const;
  return (
    <button
      {...props}
      className={`inline-flex items-center justify-center gap-2 rounded-full px-4 py-2 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-50 ${styles[variant]} ${className}`}
    >
      {children}
    </button>
  );
}

export const inputClass =
  "w-full rounded-xl border border-line bg-surface-2 px-3 py-2 text-sm text-ink placeholder:text-ink-3 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/30";

export type Period = "7" | "30" | "90";
export const PERIOD_OPTIONS: { value: Period; label: string }[] = [
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
];

export function sinceFor(period: Period): string {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - Number(period) + 1);
  return d.toISOString();
}
