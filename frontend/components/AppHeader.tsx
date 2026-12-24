"use client";

import {
  LogOut,
  Menu,
  MessageSquare,
  Sparkles,
  Target,
  Trophy,
  Tv,
  User as UserIcon,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import { ThemeToggle } from "@/components/ThemeToggle";
import { authApi } from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";

const NAV_ITEMS = [
  { href: "/", label: "Live Matches", icon: Tv, match: (p: string) => p === "/" },
  {
    href: "/matches/demo#predictions",
    label: "Predictions",
    icon: Target,
    match: () => false,
  },
  {
    href: "/matches/demo#leaderboard",
    label: "Leaderboard",
    icon: Trophy,
    match: () => false,
  },
  {
    href: "/matches/demo#chat",
    label: "Fan Chat",
    icon: MessageSquare,
    match: () => false,
  },
  {
    href: "/matches/demo#ask",
    label: "Ask the Match",
    icon: Sparkles,
    match: () => false,
  },
];

export function AppHeader() {
  const pathname = usePathname();
  const router = useRouter();
  const user = useAuthStore((state) => state.user);
  const clear = useAuthStore((state) => state.clear);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await authApi.logout();
    } catch {
      // Clear local profile metadata even if the request fails
    } finally {
      clear();
      setLoggingOut(false);
      setDrawerOpen(false);
      router.push("/");
    }
  };

  return (
    <header className="sticky top-0 z-40 border-b border-line bg-surface">
      <div className="mx-auto flex h-13 max-w-[1400px] items-center justify-between gap-4 px-3 py-2.5 sm:px-5">
        {/* Brand Wordmark */}
        <Link
          href="/"
          className="flex shrink-0 items-center gap-2 text-fg focus-visible:rounded"
        >
          <span
            aria-hidden="true"
            className="flex h-7 w-7 items-center justify-center rounded bg-accent text-xs font-black tracking-tighter text-accent-fg"
          >
            KB
          </span>
          <span className="text-[15px] font-bold tracking-tight text-fg">
            Krikbuzz
            <span className="ml-1 text-[11px] font-bold uppercase tracking-wider text-accent">
              Live
            </span>
          </span>
        </Link>

        {/* Desktop primary links */}
        <nav
          aria-label="Primary navigation"
          className="hidden items-center gap-0.5 lg:flex"
        >
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = item.match(pathname);
            return (
              <Link
                key={item.label}
                href={item.href}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-[13px] font-medium transition-colors ${
                  active
                    ? "bg-subtle text-fg"
                    : "text-fg-secondary hover:bg-subtle hover:text-fg"
                }`}
              >
                <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>

        {/* Right controls */}
        <div className="flex items-center gap-2">
          <ThemeToggle />

          {user ? (
            <div className="hidden items-center gap-2 sm:flex">
              <div className="inline-flex h-8 items-center gap-2 rounded-md border border-line bg-subtle px-2.5 text-xs">
                <UserIcon className="h-3.5 w-3.5 text-fg-muted" aria-hidden="true" />
                <span className="max-w-[8rem] truncate font-medium text-fg">
                  {user.name}
                </span>
                <span className="border-l border-line pl-2 text-[10px] font-semibold uppercase tracking-wide text-accent">
                  {user.role}
                </span>
              </div>
              <button
                type="button"
                onClick={handleLogout}
                disabled={loggingOut}
                aria-label="Log out"
                title="Log out"
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-surface px-2.5 text-xs font-medium text-fg-secondary transition-colors hover:border-line-strong hover:bg-subtle hover:text-fg disabled:opacity-50"
              >
                <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden xl:inline">Log out</span>
              </button>
            </div>
          ) : (
            <div className="hidden items-center gap-1.5 sm:flex">
              <Link
                href="/login"
                className="inline-flex h-8 items-center rounded-md border border-line bg-surface px-3 text-xs font-medium text-fg-secondary transition-colors hover:border-line-strong hover:bg-subtle hover:text-fg"
              >
                Log in
              </Link>
              <Link
                href="/signup"
                className="inline-flex h-8 items-center rounded-md bg-accent px-3 text-xs font-semibold text-accent-fg transition-colors hover:bg-accent-hover"
              >
                Sign up
              </Link>
            </div>
          )}

          {/* Mobile drawer toggle */}
          <button
            type="button"
            onClick={() => setDrawerOpen((prev) => !prev)}
            aria-expanded={drawerOpen}
            aria-controls="mobile-navigation"
            aria-label="Toggle menu"
            className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-line bg-surface text-fg-secondary hover:bg-subtle hover:text-fg lg:hidden"
          >
            {drawerOpen ? (
              <X className="h-4 w-4" aria-hidden="true" />
            ) : (
              <Menu className="h-4 w-4" aria-hidden="true" />
            )}
          </button>
        </div>
      </div>

      {/* Mobile navigation drawer */}
      {drawerOpen && (
        <nav
          id="mobile-navigation"
          aria-label="Mobile navigation"
          className="border-t border-line bg-surface px-3 py-2.5 lg:hidden"
        >
          <div className="flex flex-col gap-0.5">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              return (
                <Link
                  key={item.label}
                  href={item.href}
                  onClick={() => setDrawerOpen(false)}
                  className="inline-flex items-center gap-2 rounded-md px-2.5 py-2 text-sm font-medium text-fg-secondary hover:bg-subtle hover:text-fg"
                >
                  <Icon className="h-4 w-4" aria-hidden="true" />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </div>
          <div className="mt-2.5 border-t border-line pt-2.5 sm:hidden">
            {user ? (
              <div className="flex items-center justify-between gap-2 px-1">
                <div className="flex items-center gap-2 text-sm">
                  <UserIcon className="h-4 w-4 text-fg-muted" aria-hidden="true" />
                  <span className="font-medium text-fg">{user.name}</span>
                  <span className="text-[10px] font-semibold uppercase text-accent">
                    {user.role}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={handleLogout}
                  disabled={loggingOut}
                  className="inline-flex items-center gap-1 rounded-md border border-line px-2.5 py-1 text-xs font-medium text-fg-secondary hover:bg-subtle"
                >
                  <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Log out</span>
                </button>
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-2">
                <Link
                  href="/login"
                  onClick={() => setDrawerOpen(false)}
                  className="rounded-md border border-line px-3 py-2 text-center text-sm font-medium text-fg hover:bg-subtle"
                >
                  Log in
                </Link>
                <Link
                  href="/signup"
                  onClick={() => setDrawerOpen(false)}
                  className="rounded-md bg-accent px-3 py-2 text-center text-sm font-semibold text-accent-fg hover:bg-accent-hover"
                >
                  Sign up
                </Link>
              </div>
            )}
          </div>
        </nav>
      )}
    </header>
  );
}
