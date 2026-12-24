"use client";

import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { MatchCard } from "@/components/MatchCard";
import { RealMatchesSection } from "@/components/RealMatchesSection";
import { matchApi } from "@/lib/api";

export default function MatchListPage() {
  const matchesQuery = useQuery({
    queryKey: ["matches"],
    queryFn: () => matchApi.list(),
  });

  const matches = matchesQuery.data ?? [];
  const liveCount = matches.filter((m) => m.status.toLowerCase() === "live").length;

  return (
    <main className="mx-auto max-w-[1400px] px-3 py-6 sm:px-5 sm:py-8">
      <RealMatchesSection />

      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-base font-bold tracking-tight text-fg sm:text-lg">
              Simulated Match Centre
            </h1>
            {liveCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded bg-live px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white">
                <span
                  className="h-1.5 w-1.5 rounded-full bg-white animate-live-dot"
                  aria-hidden="true"
                />
                {liveCount} Live
              </span>
            )}
          </div>
          <p className="mt-0.5 text-xs text-fg-secondary">
            Ball-by-ball WebSocket stream with AI commentary, over predictions, fan chat, and grounded Q&amp;A.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void matchesQuery.refetch()}
          disabled={matchesQuery.isFetching}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-surface px-3 text-xs font-medium text-fg-secondary transition-colors hover:border-line-strong hover:text-fg disabled:opacity-50"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${matchesQuery.isFetching ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          <span>Refresh</span>
        </button>
      </div>

      <section aria-label="Available matches" className="mt-4">
        {matchesQuery.isPending ? (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
            {[1, 2, 3].map((i) => (
              <div
                key={i}
                className="h-36 animate-pulse rounded-md border border-line bg-surface"
              />
            ))}
          </div>
        ) : matchesQuery.isError ? (
          <div
            role="alert"
            className="rounded-md border border-danger/30 bg-danger-subtle p-6 text-center"
          >
            <p className="text-sm font-medium text-danger">
              {matchesQuery.error instanceof Error
                ? matchesQuery.error.message
                : "Could not load matches."}
            </p>
            <button
              type="button"
              onClick={() => void matchesQuery.refetch()}
              className="mt-3 rounded border border-danger/40 px-3 py-1.5 text-xs font-semibold text-danger hover:bg-danger/10"
            >
              Try again
            </button>
          </div>
        ) : matches.length === 0 ? (
          <div className="rounded-md border border-line bg-surface p-10 text-center">
            <p className="text-sm font-medium text-fg">No matches available</p>
            <p className="mt-1 text-xs text-fg-muted">
              Start the FastAPI backend to seed the live demo match.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
            {matches.map((match) => (
              <MatchCard key={match.id} match={match} />
            ))}
          </div>
        )}
      </section>
    </main>
  );
}
