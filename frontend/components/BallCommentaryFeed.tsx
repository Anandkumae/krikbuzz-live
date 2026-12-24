import type { BallRecord } from "@/lib/types";

export type CommentaryMeta = {
  source: "ai" | "fallback";
  text: string;
};

function deliveryBadge(ball: BallRecord): { label: string; className: string } {
  if (ball.is_wicket) {
    return { label: "W", className: "bg-live text-white" };
  }
  if (ball.batter_runs === 6) {
    return { label: "6", className: "bg-six text-white" };
  }
  if (ball.batter_runs === 4) {
    return { label: "4", className: "bg-accent text-accent-fg" };
  }
  if (ball.extras > 0 && ball.extra_type) {
    const abbr =
      ball.extra_type === "wide"
        ? "wd"
        : ball.extra_type === "no_ball"
          ? "nb"
          : ball.extra_type === "leg_bye"
            ? "lb"
            : "b";
    return {
      label: `${ball.total_runs}${abbr}`,
      className: "border border-warn/40 bg-warn-subtle text-warn",
    };
  }
  return {
    label: String(ball.total_runs),
    className: "border border-line bg-subtle text-fg",
  };
}

function formatTimestamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function BallCommentaryFeed({
  balls,
  commentaryMap,
  isLoading,
  errorMessage,
}: {
  balls: BallRecord[];
  commentaryMap: Record<number, CommentaryMeta>;
  isLoading: boolean;
  errorMessage: string | null;
}) {
  const ordered = [...balls].sort((a, b) => b.seq - a.seq);

  return (
    <section
      aria-label="Ball-by-ball commentary"
      className="rounded-md border border-line bg-surface"
    >
      <header className="flex items-center justify-between border-b border-line px-4 py-2.5 sm:px-5">
        <h2 className="text-xs font-bold uppercase tracking-wider text-fg">
          Commentary
        </h2>
        <span className="text-xs tabular-nums text-fg-muted">
          {balls.length} deliveries
        </span>
      </header>

      <div className="max-h-[36rem] overflow-y-auto divide-y divide-line">
        {isLoading ? (
          <div className="space-y-3 p-4">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-10 animate-pulse rounded bg-subtle" />
            ))}
          </div>
        ) : errorMessage ? (
          <p role="alert" className="p-4 text-sm text-danger">
            {errorMessage}
          </p>
        ) : ordered.length === 0 ? (
          <p className="px-5 py-10 text-center text-sm text-fg-muted">
            No deliveries bowled yet. Ball-by-ball commentary appears here live.
          </p>
        ) : (
          ordered.map((ball) => {
            const badge = deliveryBadge(ball);
            const liveMeta = commentaryMap[ball.seq];
            const commentaryText = liveMeta?.text ?? ball.commentary;

            return (
              <article
                key={ball.id}
                className="flex items-start gap-3 px-4 py-3 transition-colors hover:bg-subtle/60 sm:px-5"
              >
                <div className="flex w-10 shrink-0 flex-col items-center gap-1 pt-0.5">
                  <span className="text-xs font-semibold tabular-nums text-fg-secondary">
                    {ball.over_number - 1}.{ball.ball_number}
                  </span>
                  <span
                    className={`inline-flex h-6 min-w-[1.6rem] items-center justify-center rounded px-1 text-[11px] font-bold tabular-nums ${badge.className}`}
                  >
                    {badge.label}
                  </span>
                </div>

                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
                    <p className="text-xs font-semibold text-fg">
                      {ball.bowler} to {ball.batter}
                      {ball.is_wicket && ball.dismissal_type && (
                        <span className="ml-2 text-[11px] font-bold uppercase text-live">
                          {ball.dismissal_type.replace("_", " ")}
                        </span>
                      )}
                      {ball.extras > 0 && ball.extra_type && (
                        <span className="ml-2 text-[11px] font-semibold uppercase text-warn">
                          +{ball.extras} {ball.extra_type.replace("_", " ")}
                        </span>
                      )}
                    </p>
                    <div className="flex items-center gap-2 text-[11px] text-fg-muted">
                      {liveMeta?.source === "ai" && (
                        <span className="font-semibold uppercase text-accent">
                          AI
                        </span>
                      )}
                      <time
                        dateTime={ball.created_at}
                        className="tabular-nums"
                      >
                        {formatTimestamp(ball.created_at)}
                      </time>
                    </div>
                  </div>
                  <p className="mt-1 text-[13px] leading-snug text-fg-secondary">
                    {commentaryText ?? "Generating commentary…"}
                  </p>
                </div>
              </article>
            );
          })
        )}
      </div>
    </section>
  );
}
