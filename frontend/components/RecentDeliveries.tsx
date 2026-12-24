import type { BallRecord } from "@/lib/types";

function ballMeta(ball: BallRecord): { label: string; className: string } {
  if (ball.is_wicket) {
    return {
      label: "W",
      className: "bg-live text-white border-live",
    };
  }
  if (ball.extra_type === "wide") {
    return {
      label: `${ball.total_runs}wd`,
      className: "bg-warn-subtle text-warn border-warn/40",
    };
  }
  if (ball.extra_type === "no_ball") {
    return {
      label: `${ball.total_runs}nb`,
      className: "bg-warn-subtle text-warn border-warn/40",
    };
  }
  if (ball.extra_type === "bye" || ball.extra_type === "leg_bye") {
    return {
      label: `${ball.extras}${ball.extra_type === "bye" ? "b" : "lb"}`,
      className: "bg-subtle text-fg-secondary border-line-strong",
    };
  }
  if (ball.batter_runs === 6) {
    return {
      label: "6",
      className: "bg-six text-white border-six",
    };
  }
  if (ball.batter_runs === 4) {
    return {
      label: "4",
      className: "bg-accent text-accent-fg border-accent",
    };
  }
  if (ball.batter_runs === 0) {
    return {
      label: "0",
      className: "bg-subtle text-fg-muted border-line",
    };
  }
  return {
    label: String(ball.total_runs),
    className: "bg-surface text-fg border-line-strong",
  };
}

export function RecentDeliveries({ balls }: { balls: BallRecord[] }) {
  const recent = balls.slice(-12);

  return (
    <div className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-2.5 sm:px-5">
      <span className="shrink-0 text-[11px] font-semibold uppercase tracking-wider text-fg-muted">
        Recent
      </span>
      {recent.length === 0 ? (
        <span className="text-xs text-fg-muted">Awaiting first delivery</span>
      ) : (
        <div
          className="flex flex-wrap items-center gap-1"
          aria-label="Recent ball outcomes"
        >
          {recent.map((ball, idx) => {
            const meta = ballMeta(ball);
            const showOverBreak =
              idx > 0 && ball.over_number !== recent[idx - 1].over_number;
            return (
              <div key={ball.id} className="flex items-center gap-1">
                {showOverBreak && (
                  <span
                    className="mx-1 h-4 w-px bg-line-strong"
                    aria-hidden="true"
                  />
                )}
                <span
                  title={`Over ${ball.over_number - 1}.${ball.ball_number} — ${ball.bowler} to ${ball.batter}: ${ball.total_runs} run(s)${ball.is_wicket ? ", wicket" : ""}`}
                  className={`inline-flex h-6 min-w-[1.5rem] items-center justify-center rounded-full border px-1 text-[11px] font-bold tabular-nums ${meta.className}`}
                >
                  {meta.label}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
