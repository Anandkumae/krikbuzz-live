import { ChevronRight } from "lucide-react";
import Link from "next/link";
import type { MatchSummary } from "@/lib/types";

export function MatchCard({ match }: { match: MatchSummary }) {
  const isLive = match.status.toLowerCase() === "live";
  const score = match.score;

  return (
    <Link
      href={`/matches/${encodeURIComponent(match.id)}`}
      className="group block rounded-md border border-line bg-surface transition-colors hover:border-line-strong"
    >
      <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-2">
        <span className="truncate text-[11px] font-semibold uppercase tracking-wider text-fg-muted">
          {score
            ? `Innings ${score.innings_number} · Cycle ${match.current_cycle}`
            : match.id}
        </span>
        {isLive ? (
          <span className="inline-flex shrink-0 items-center gap-1 rounded bg-live px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white">
            <span
              className="h-1.5 w-1.5 rounded-full bg-white animate-live-dot"
              aria-hidden="true"
            />
            Live
          </span>
        ) : (
          <span className="text-[11px] font-semibold uppercase tracking-wider text-fg-muted">
            {match.status}
          </span>
        )}
      </div>

      <div className="px-4 py-3.5">
        <div className="space-y-2">
          <div className="flex items-center justify-between gap-3">
            <span className="truncate text-sm font-semibold text-fg">
              {match.team_a}
            </span>
            {score && score.batting_team === match.team_a ? (
              <span className="shrink-0 text-sm font-bold tabular-nums text-fg">
                {score.runs}/{score.wickets}{" "}
                <span className="font-normal text-fg-secondary">
                  ({score.overs})
                </span>
              </span>
            ) : (
              <span className="text-xs text-fg-muted">
                {score ? "Bowling" : "—"}
              </span>
            )}
          </div>

          <div className="flex items-center justify-between gap-3">
            <span className="truncate text-sm font-semibold text-fg">
              {match.team_b}
            </span>
            {score && score.batting_team === match.team_b ? (
              <span className="shrink-0 text-sm font-bold tabular-nums text-fg">
                {score.runs}/{score.wickets}{" "}
                <span className="font-normal text-fg-secondary">
                  ({score.overs})
                </span>
              </span>
            ) : (
              <span className="text-xs text-fg-muted">
                {score ? "Bowling" : "—"}
              </span>
            )}
          </div>
        </div>
      </div>

      <div className="flex items-center justify-between border-t border-line bg-subtle/40 px-4 py-2 text-xs">
        <span className="tabular-nums text-fg-secondary">
          {score ? `CRR ${score.run_rate.toFixed(2)}` : "Awaiting first ball"}
        </span>
        <span className="inline-flex items-center gap-0.5 font-semibold text-accent group-hover:underline">
          Match Centre
          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
        </span>
      </div>
    </Link>
  );
}
