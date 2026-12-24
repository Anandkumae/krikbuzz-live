import { RecentDeliveries } from "@/components/RecentDeliveries";
import type { BallRecord, MatchSummary } from "@/lib/types";

function formatOvers(legalBalls: number): string {
  return `${Math.floor(legalBalls / 6)}.${legalBalls % 6}`;
}

export function LiveScoreboard({
  match,
  balls,
  lastSeq,
  flashKey,
}: {
  match: MatchSummary;
  balls: BallRecord[];
  lastSeq: number;
  flashKey: number;
}) {
  const score = match.score;
  const latestBall = balls.length > 0 ? balls[balls.length - 1] : null;
  const currentBatterName = latestBall?.batter ?? null;
  const currentBowlerName = latestBall?.bowler ?? null;

  const currentBatterStats = score?.batters.find(
    (b) => b.batter === currentBatterName,
  );
  const currentBowlerStats = score?.bowlers.find(
    (b) => b.bowler === currentBowlerName,
  );

  const strikeRate =
    currentBatterStats && currentBatterStats.balls_faced > 0
      ? ((currentBatterStats.runs / currentBatterStats.balls_faced) * 100).toFixed(1)
      : "0.0";

  const economy =
    currentBowlerStats && currentBowlerStats.legal_balls > 0
      ? (
          currentBowlerStats.runs_conceded /
          (currentBowlerStats.legal_balls / 6)
        ).toFixed(2)
      : "0.00";

  return (
    <section
      aria-label="Live scoreboard"
      className="rounded-md border border-line bg-surface"
    >
      <div
        key={flashKey}
        className="animate-score-tick px-4 py-4 sm:px-5 sm:py-5"
      >
        {score ? (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-center">
            {/* Primary Score Column */}
            <div className="lg:col-span-5">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-semibold uppercase tracking-wider text-fg-secondary">
                  {score.batting_team}
                </p>
                <span className="text-[11px] font-medium tabular-nums text-fg-muted">
                  Seq #{lastSeq || (latestBall?.seq ?? 0)}
                </span>
              </div>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-2.5">
                <span className="text-3xl font-extrabold tracking-tight tabular-nums text-fg sm:text-4xl">
                  {score.runs}/{score.wickets}
                </span>
                <span className="text-base font-medium tabular-nums text-fg-secondary sm:text-lg">
                  ({score.overs} ov)
                </span>
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-fg-secondary">
                <span>
                  CRR{" "}
                  <strong className="font-semibold tabular-nums text-fg">
                    {score.run_rate.toFixed(2)}
                  </strong>
                </span>
                <span>
                  This over{" "}
                  <strong className="font-semibold tabular-nums text-fg">
                    {score.current_over_runs}
                  </strong>
                </span>
                <span>
                  Extras{" "}
                  <strong className="font-semibold tabular-nums text-fg">
                    {score.extras}
                  </strong>
                </span>
              </div>
            </div>

            {/* Active Batter & Bowler Strip (table-like, no nested cards) */}
            <div className="overflow-x-auto border-t border-line pt-3 lg:col-span-7 lg:border-l lg:border-t-0 lg:pl-5 lg:pt-0">
              <table className="w-full min-w-[20rem] text-left text-xs">
                <thead className="border-b border-line text-[11px] uppercase tracking-wider text-fg-muted">
                  <tr>
                    <th scope="col" className="pb-1.5 font-medium">
                      Batter
                    </th>
                    <th scope="col" className="pb-1.5 text-right font-medium">
                      R (B)
                    </th>
                    <th scope="col" className="pb-1.5 text-right font-medium">
                      4s
                    </th>
                    <th scope="col" className="pb-1.5 text-right font-medium">
                      6s
                    </th>
                    <th scope="col" className="pb-1.5 text-right font-medium">
                      SR
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <tr className="border-b border-line/70">
                    <td className="py-2 font-semibold text-fg">
                      {currentBatterName ?? "—"}
                      {currentBatterName ? (
                        <span className="ml-0.5 text-accent" aria-hidden="true">
                          *
                        </span>
                      ) : null}
                    </td>
                    <td className="py-2 text-right font-semibold tabular-nums text-fg">
                      {currentBatterStats
                        ? `${currentBatterStats.runs} (${currentBatterStats.balls_faced})`
                        : "0 (0)"}
                    </td>
                    <td className="py-2 text-right tabular-nums text-fg-secondary">
                      {currentBatterStats?.fours ?? 0}
                    </td>
                    <td className="py-2 text-right tabular-nums text-fg-secondary">
                      {currentBatterStats?.sixes ?? 0}
                    </td>
                    <td className="py-2 text-right tabular-nums text-fg-secondary">
                      {strikeRate}
                    </td>
                  </tr>
                </tbody>
              </table>

              <table className="mt-2.5 w-full min-w-[20rem] text-left text-xs">
                <thead className="border-b border-line text-[11px] uppercase tracking-wider text-fg-muted">
                  <tr>
                    <th scope="col" className="pb-1.5 font-medium">
                      Bowler
                    </th>
                    <th scope="col" className="pb-1.5 text-right font-medium">
                      O
                    </th>
                    <th scope="col" className="pb-1.5 text-right font-medium">
                      R
                    </th>
                    <th scope="col" className="pb-1.5 text-right font-medium">
                      W
                    </th>
                    <th scope="col" className="pb-1.5 text-right font-medium">
                      Econ
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td className="pt-2 font-semibold text-fg">
                      {currentBowlerName ?? "—"}
                    </td>
                    <td className="pt-2 text-right tabular-nums text-fg-secondary">
                      {currentBowlerStats
                        ? formatOvers(currentBowlerStats.legal_balls)
                        : "0.0"}
                    </td>
                    <td className="pt-2 text-right tabular-nums text-fg-secondary">
                      {currentBowlerStats?.runs_conceded ?? 0}
                    </td>
                    <td className="pt-2 text-right font-semibold tabular-nums text-fg">
                      {currentBowlerStats?.wickets ?? 0}
                    </td>
                    <td className="pt-2 text-right tabular-nums text-fg-secondary">
                      {economy}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        ) : (
          <p className="text-sm text-fg-secondary">
            Waiting for the first delivery of this match…
          </p>
        )}
      </div>

      <RecentDeliveries balls={balls} />
    </section>
  );
}
