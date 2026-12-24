import type { LeaderboardEntry } from "@/lib/types";
import { useAuthStore } from "@/stores/authStore";

export function LeaderboardTable({
  entries,
  isLoading,
  errorMessage,
}: {
  entries: LeaderboardEntry[];
  isLoading: boolean;
  errorMessage: string | null;
}) {
  const user = useAuthStore((state) => state.user);
  const myEntry = user
    ? entries.find((entry) => entry.user_id === user.id)
    : undefined;

  return (
    <section
      id="leaderboard"
      aria-label="Prediction leaderboard"
      className="scroll-mt-20 rounded-md border border-line bg-surface"
    >
      <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
        <h2 className="text-xs font-bold uppercase tracking-wider text-fg">
          Leaderboard
        </h2>
        {myEntry ? (
          <span className="text-xs font-semibold tabular-nums text-accent">
            Rank #{myEntry.rank} · {myEntry.total_points} pts
          </span>
        ) : (
          <span className="text-[11px] text-fg-muted">
            {entries.length} players
          </span>
        )}
      </header>

      {isLoading ? (
        <div className="space-y-2 p-4">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-8 animate-pulse rounded bg-subtle" />
          ))}
        </div>
      ) : errorMessage ? (
        <p role="alert" className="p-4 text-xs text-danger">
          {errorMessage}
        </p>
      ) : entries.length === 0 ? (
        <p className="px-4 py-8 text-center text-xs text-fg-muted">
          No predictions have been scored yet.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[20rem] text-left text-xs">
            <thead className="border-b border-line bg-subtle/60 text-[11px] uppercase tracking-wider text-fg-muted">
              <tr>
                <th scope="col" className="px-4 py-2 font-medium">
                  Rank
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Player
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Pts
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Exact
                </th>
                <th scope="col" className="px-4 py-2 text-right font-medium">
                  Total
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {entries.map((entry) => {
                const isMe = user?.id === entry.user_id;
                return (
                  <tr
                    key={entry.user_id}
                    className={
                      isMe ? "bg-accent-subtle" : "hover:bg-subtle/40"
                    }
                  >
                    <td className="px-4 py-2 font-bold tabular-nums text-fg-secondary">
                      {entry.rank}
                    </td>
                    <td className="px-3 py-2 font-medium text-fg">
                      <span className="truncate">{entry.display_name}</span>
                      {isMe && (
                        <span className="ml-1.5 text-[10px] font-bold uppercase text-accent">
                          You
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right font-bold tabular-nums text-fg">
                      {entry.total_points}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-fg-secondary">
                      {entry.correct_predictions}
                    </td>
                    <td className="px-4 py-2 text-right tabular-nums text-fg-muted">
                      {entry.total_predictions}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
