"use client";

// Currency: every cost is stored in USD. The dashboard shows AUD first with USD in brackets,
// using the backend's daily ECB rate (or a fixed fallback rate when it can't be fetched).
import { createContext, useContext, useEffect, useState } from "react";
import { api, type Fx } from "@/lib/api";
import { money } from "@/lib/format";

type FxState = { rate: number; source: Fx["source"] | "loading"; asOf: string | null };

const FxContext = createContext<FxState>({ rate: 1.5, source: "loading", asOf: null });

export function FxProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<FxState>({ rate: 1.5, source: "loading", asOf: null });
  useEffect(() => {
    let alive = true;
    api<Fx>("fx")
      .then((fx) => alive && setState({ rate: Number(fx.usd_to_aud), source: fx.source, asOf: fx.as_of }))
      .catch(() => alive && setState((s) => ({ ...s, source: "fallback" })));
    return () => {
      alive = false;
    };
  }, []);
  return <FxContext.Provider value={state}>{children}</FxContext.Provider>;
}

export function useFx() {
  return useContext(FxContext);
}

export function toAud(usd: number, rate: number) {
  return usd * rate;
}

/** "A$1.50 (US$1.00)". Pass the USD value as a number or the API's decimal string. */
export function Money({
  usd,
  className = "",
  hideUsd = false,
  stacked = false,
}: {
  usd: number | string | null | undefined;
  className?: string;
  hideUsd?: boolean;
  /** Put the USD amount on its own line, for narrow columns. */
  stacked?: boolean;
}) {
  const { rate } = useFx();
  if (usd === null || usd === undefined || usd === "") return <span className={className}>—</span>;
  const value = Number(usd);
  return (
    <span className={`tabular ${className}`}>
      {money(value * rate, "AUD")}
      {!hideUsd && <span className={`text-ink-3 font-normal ${stacked ? "block text-xs" : ""}`}> ({money(value, "USD")})</span>}
    </span>
  );
}

/** One line under the page heading that says which exchange rate is in use. */
export function FxNote() {
  const { rate, source, asOf } = useFx();
  if (source === "loading") return null;
  const text =
    source === "ecb"
      ? `US$1 = A$${rate.toFixed(4)} (European Central Bank rate${asOf ? `, ${asOf}` : ""})`
      : `US$1 = A$${rate.toFixed(2)} (fixed fallback rate, live rate unavailable)`;
  return <p className="text-xs text-ink-3">{text}</p>;
}
