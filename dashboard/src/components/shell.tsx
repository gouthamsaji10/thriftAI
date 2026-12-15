"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { FxProvider } from "./fx";

const NAV = [
  { href: "/", label: "Overview", icon: "◈" },
  { href: "/breakdown", label: "Breakdown", icon: "▤" },
  { href: "/live", label: "Live feed", icon: "◉" },
  { href: "/routing", label: "Routing", icon: "⇄" },
  { href: "/budgets", label: "Budgets & alerts", icon: "◔" },
  { href: "/keys", label: "API keys", icon: "⚿" },
];

export function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  async function logout() {
    await fetch("/api/auth/logout", { method: "POST" });
    // A full page load on purpose: it drops all client state when the session changes.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.href = "/login";
  }

  return (
    <FxProvider>
      <div className="flex min-h-screen">
        <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-line bg-[#120724] px-4 py-6 md:flex">
          <Logo />
          <nav className="mt-8 flex flex-col gap-1" aria-label="Main">
            {NAV.map((item) => {
              const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={`flex items-center gap-3 rounded-xl px-3 py-2 text-sm transition ${
                    active ? "glow-gradient font-medium text-white shadow-[0_0_24px_-8px_#ff2db4]" : "text-ink-2 hover:bg-surface hover:text-ink"
                  }`}
                >
                  <span aria-hidden className="w-4 text-center">{item.icon}</span>
                  {item.label}
                </Link>
              );
            })}
          </nav>
          <button onClick={logout} className="mt-auto rounded-xl px-3 py-2 text-left text-sm text-ink-3 hover:bg-surface hover:text-ink">
            Log out
          </button>
        </aside>

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex items-center justify-between border-b border-line px-4 py-3 md:hidden">
            <Logo />
            <button onClick={logout} className="text-sm text-ink-3">Log out</button>
          </header>
          <nav className="flex gap-1 overflow-x-auto border-b border-line px-3 py-2 md:hidden" aria-label="Main (mobile)">
            {NAV.map((item) => (
              <Link key={item.href} href={item.href} className={`whitespace-nowrap rounded-full px-3 py-1 text-xs ${(item.href === "/" ? pathname === "/" : pathname.startsWith(item.href)) ? "glow-gradient text-white" : "text-ink-2"}`}>
                {item.label}
              </Link>
            ))}
          </nav>
          <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-8 md:px-8">{children}</main>
        </div>
      </div>
    </FxProvider>
  );
}

export function Logo() {
  return (
    <div className="flex items-center gap-2.5">
      <span className="glow-gradient flex h-8 w-8 items-center justify-center rounded-xl text-sm font-bold text-white shadow-[0_0_20px_-4px_#ff2db4]">T</span>
      <span className="text-lg font-semibold tracking-tight">
        Thrift <span className="bg-gradient-to-r from-[#ff2db4] to-[#a13bff] bg-clip-text text-transparent">AI</span>
      </span>
    </div>
  );
}
