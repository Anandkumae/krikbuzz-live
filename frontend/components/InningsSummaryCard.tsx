"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { matchApi } from "@/lib/api";

export function InningsSummaryCard({ matchId }: { matchId: string }) {
  const queryClient = useQueryClient();

  const summariesQuery = useQuery({
    queryKey: ["match", matchId, "summaries"],
    queryFn: () => matchApi.summaries(matchId),
  });

  const generateMutation = useMutation({
    mutationFn: () => matchApi.generateSummaries(matchId),
    onSuccess: (data) => {
      queryClient.setQueryData(["match", matchId, "summaries"], data);
    },
  });

  const summaries = summariesQuery.data ?? [];

  return (
    <section
      aria-label="Innings summaries"
      className="rounded-md border border-line bg-surface"
    >
      <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5 sm:px-5">
        <h2 className="text-xs font-bold uppercase tracking-wider text-fg">
          Innings Summaries
        </h2>
        <button
          type="button"
          onClick={() => generateMutation.mutate()}
          disabled={generateMutation.isPending}
          className="inline-flex items-center gap-1 rounded border border-line px-2 py-1 text-[11px] font-medium text-fg-secondary transition-colors hover:border-line-strong hover:text-fg disabled:opacity-50"
        >
          <RefreshCw
            className={`h-3 w-3 ${generateMutation.isPending ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          <span>Sync</span>
        </button>
      </header>

      <div className="divide-y divide-line">
        {summariesQuery.isPending ? (
          <div className="p-4">
            <div className="h-16 animate-pulse rounded bg-subtle" />
          </div>
        ) : summaries.length === 0 ? (
          <p className="px-5 py-6 text-center text-xs text-fg-muted">
            Summaries appear once an innings concludes.
          </p>
        ) : (
          summaries.map((summary) => (
            <article key={summary.id} className="px-4 py-3.5 sm:px-5">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h3 className="text-sm font-semibold text-fg">
                  {summary.batting_team}{" "}
                  <span className="tabular-nums text-fg-secondary">
                    {summary.score_line}
                  </span>
                </h3>
                <span className="text-[11px] font-medium uppercase tracking-wide text-fg-muted">
                  Inn {summary.innings_number} ·{" "}
                  {summary.source === "ai" ? "AI" : "Verified"}
                </span>
              </div>
              <ul className="mt-2 list-disc space-y-1 pl-4 text-xs leading-relaxed text-fg-secondary">
                {summary.highlights.map((item, idx) => (
                  <li key={idx}>{item}</li>
                ))}
              </ul>
            </article>
          ))
        )}
      </div>
    </section>
  );
}
