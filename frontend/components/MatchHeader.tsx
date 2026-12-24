import { ArrowLeft, Play } from "lucide-react";
import Link from "next/link";
import { ConnectionStatus } from "@/components/ConnectionStatus";
import { WicketNotificationToggle } from "@/components/WicketNotificationToggle";
import type { ConnectionStatus as WsStatus, MatchSummary } from "@/lib/types";

export function MatchHeader({
  match,
  connectionStatus,
  wicketAlertsEnabled,
  onToggleWicketAlerts,
  isAdmin,
  simPending,
  simFeedback,
  onSimulateBall,
}: {
  match: MatchSummary;
  connectionStatus: WsStatus;
  wicketAlertsEnabled: boolean;
  onToggleWicketAlerts: (next: boolean) => void;
  isAdmin: boolean;
  simPending: boolean;
  simFeedback: string | null;
  onSimulateBall: () => void;
}) {
  const isLive = match.status.toLowerCase() === "live";

  return (
    <div className="border-b border-line bg-surface">
      <div className="mx-auto max-w-[1400px] px-3 py-3 sm:px-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-3">
            <Link
              href="/"
              aria-label="Back to all matches"
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded border border-line text-fg-secondary transition-colors hover:border-line-strong hover:bg-subtle hover:text-fg"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                {isLive && (
                  <span className="inline-flex items-center gap-1 rounded bg-live px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-white">
                    <span
                      className="h-1.5 w-1.5 rounded-full bg-white animate-live-dot"
                      aria-hidden="true"
                    />
                    Live
                  </span>
                )}
                <h1 className="truncate text-sm font-bold text-fg sm:text-base">
                  {match.name}
                </h1>
              </div>
              <p className="mt-0.5 text-xs text-fg-secondary">
                {match.team_a} vs {match.team_b}
                {match.score
                  ? ` · Innings ${match.score.innings_number} · Cycle ${match.current_cycle}`
                  : ` · ${match.status}`}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <ConnectionStatus status={connectionStatus} compact />
            <WicketNotificationToggle
              matchId={match.id}
              enabled={wicketAlertsEnabled}
              onToggle={onToggleWicketAlerts}
            />
            {isAdmin && (
              <div className="flex items-center gap-2">
                {simFeedback && (
                  <span className="hidden text-xs text-fg-muted xl:inline">
                    {simFeedback}
                  </span>
                )}
                <button
                  type="button"
                  disabled={simPending}
                  onClick={onSimulateBall}
                  className="inline-flex h-7 items-center gap-1 rounded bg-accent px-2.5 text-xs font-semibold text-accent-fg transition-colors hover:bg-accent-hover disabled:opacity-50"
                >
                  <Play className="h-3 w-3" aria-hidden="true" />
                  <span>{simPending ? "Bowling…" : "Simulate"}</span>
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
