"use client";

import { useState } from "react";
import { Logo } from "@/components/shell";
import { Button, inputClass } from "@/components/ui";

export default function LoginPage() {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ password }),
      });
      if (res.ok) {
        // A full page load on purpose: it drops all client state when the session changes.
        // eslint-disable-next-line @next/next/no-location-assign-relative-destination
        window.location.href = "/";
        return;
      }
      setError(res.status === 401 ? "That password isn't right." : `Login failed (${res.status}).`);
    } catch {
      setError("Can't reach the dashboard server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="relative flex min-h-screen items-center justify-center overflow-hidden px-4">
      <div aria-hidden className="pointer-events-none absolute -top-40 left-1/2 h-[28rem] w-[28rem] -translate-x-1/2 rounded-full bg-[#ff2db4]/25 blur-3xl" />
      <div aria-hidden className="pointer-events-none absolute -bottom-40 right-1/4 h-[24rem] w-[24rem] rounded-full bg-[#7b3dff]/30 blur-3xl" />
      <form onSubmit={submit} className="relative w-full max-w-sm rounded-3xl border border-line bg-surface/90 p-8 shadow-2xl backdrop-blur">
        <Logo />
        <h1 className="mt-6 text-xl font-semibold">Sign in</h1>
        <p className="mt-1 text-sm text-ink-2">See where your company&apos;s Claude API money goes.</p>
        <label htmlFor="password" className="mt-6 block text-xs font-medium text-ink-2">
          Password
        </label>
        <input
          id="password"
          type="password"
          autoComplete="current-password"
          autoFocus
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className={`${inputClass} mt-1.5`}
        />
        {error && (
          <p role="alert" className="mt-3 text-sm text-bad">
            {error}
          </p>
        )}
        <Button type="submit" disabled={busy || !password} className="mt-6 w-full">
          {busy ? "Signing in…" : "Sign in"}
        </Button>
      </form>
    </main>
  );
}
