"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { liveCricketApi } from "@/lib/api";
import type { LiveCricketMatch } from "@/lib/types";

function RealMatchCard({ match }: { match: LiveCricketMatch }) {
  const isLive = match.match_state === "live";
  const isResult = match.match_state === "result";

  return (
    <article className="flex flex-col rounded-md border border-line bg-surface">
      <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-2">
        <span className="truncate text-[11px] font-semibold uppercase tracking-wider text-fg-muted">
          {match.match_type.toUpperCase()} · {match.series}
        </span>
        {isLive ? (
          <span className="inline-flex shrink-0 items-center gap-1 rounded bg-live px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white">
            <span
              className="h-1.5 w-1.5 rounded-full bg-white animate-live-dot"
              aria-hidden="true"
            />
            Live
          </span>
        ) : isResult ? (
          <span className="shrink-0 text-[10px] font-semibold uppercase tracking-wider text-fg-muted">
            Result
          </span>
        ) : (
          <span className="shrink-0 text-[10px] font-semibold uppercase tracking-wider text-fg-secondary">
            Upcoming
          </span>
        )}
      </div>

      <div className="flex-1 space-y-2.5 px-4 py-3.5">
        <div className="flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            {match.team_1_img ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={match.team_1_img}
                alt=""
                className="h-5 w-5 shrink-0 rounded-full object-cover"
              />
            ) : null}
            <span className="truncate text-sm font-semibold text-fg">
              {match.team_1}
            </span>
          </div>
          <span className="shrink-0 text-sm font-bold tabular-nums text-fg">
            {match.team_1_score || "—"}
          </span>
        </div>

        <div className="flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            {match.team_2_img ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={match.team_2_img}
                alt=""
                className="h-5 w-5 shrink-0 rounded-full object-cover"
              />
            ) : null}
            <span className="truncate text-sm font-semibold text-fg">
              {match.team_2}
            </span>
          </div>
          <span className="shrink-0 text-sm font-bold tabular-nums text-fg">
            {match.team_2_score || "—"}
          </span>
        </div>
      </div>

      <div className="border-t border-line bg-subtle/40 px-4 py-2">
        <p
          className={`truncate text-xs font-medium ${
            isLive ? "text-accent" : "text-fg-secondary"
          }`}
        >
          {match.status || "Match scheduled"}
        </p>
      </div>
    </article>
  );
}

export function RealMatchesSection() {
  const queryClient = useQueryClient();

  const feedQuery = useQuery({
    queryKey: ["live-cricket", "matches"],
    queryFn: () => liveCricketApi.matches(6),
    staleTime: 60_000,
  });

  const syncMutation = useMutation({
    mutationFn: () => liveCricketApi.sync(6),
    onSuccess: (data) => {
      queryClient.setQueryData(["live-cricket", "matches"], data);
    },
  });

  const feed = feedQuery.data;
  const quota = feed?.quota;
  const fetchedTime = feed?.fetched_at
    ? new Date(feed.fetched_at).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
      })
    : null;

  if (feed && !quota?.configured && feed.matches.length === 0) {
    return null;
  }

  return (
    <section aria-label="Real-world live cricket scores" className="mb-8">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-line pb-3">
        <div>
          <h2 className="text-base font-bold tracking-tight text-fg sm:text-lg">
            International &amp; Real-Time Scores
          </h2>
          <p className="mt-0.5 text-xs text-fg-secondary">
            Live CricAPI feed (cached server-side to protect free-tier quota)
            {fetchedTime ? ` · Synced ${fetchedTime}` : ""}
            {quota
              ? ` · ${quota.hits_today}/${quota.daily_limit} daily hits used`
              : ""}
          </p>
        </div>

        <button
          type="button"
          onClick={() => syncMutation.mutate()}
          disabled={syncMutation.isPending || Boolean(quota?.quota_exhausted)}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border border-line bg-surface px-3 text-xs font-medium text-fg-secondary transition-colors hover:border-line-strong hover:text-fg disabled:cursor-not-allowed disabled:opacity-50"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${syncMutation.isPending ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          <span>{syncMutation.isPending ? "Syncing…" : "Sync Live"}</span>
        </button>
      </div>

      {feed?.message && (
        <p className="mt-2.5 text-xs text-fg-muted" role="status">
          {feed.message}
        </p>
      )}

      {feedQuery.isPending ? (
        <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          {[1, 2, 3].map((i) => (
            <div
              key={i}
              className="h-36 animate-pulse rounded-md border border-line bg-surface"
            />
          ))}
        </div>
      ) : feedQuery.isError ? (
        <p
          role="alert"
          className="mt-4 rounded-md border border-danger/30 bg-danger-subtle px-4 py-3 text-xs text-danger"
        >
          Could not load real-time cricket scores right now.
        </p>
      ) : !feed || feed.matches.length === 0 ? (
        <p className="mt-4 rounded-md border border-line bg-surface px-4 py-6 text-center text-xs text-fg-muted">
          No active real-world matches cached yet. Click Sync Live to fetch.
        </p>
      ) : (
        <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          {feed.matches.map((match) => (
            <RealMatchCard key={match.id} match={match} />
          ))}
        </div>
      )}
    </section>
  );
}
