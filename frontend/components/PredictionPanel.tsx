"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { ApiError, matchApi } from "@/lib/api";
import type { MatchSummary, PredictionBucket } from "@/lib/types";
import { useAuthStore } from "@/stores/authStore";

const BUCKETS: { value: PredictionBucket; label: string }[] = [
  { value: "0-5", label: "0–5 runs" },
  { value: "6-10", label: "6–10 runs" },
  { value: "11+", label: "11+ runs" },
];

export function PredictionPanel({ match }: { match: MatchSummary }) {
  const user = useAuthStore((state) => state.user);
  const queryClient = useQueryClient();

  const currentInnings = match.score?.innings_number ?? match.current_innings ?? 1;
  const currentOverNumber = match.score?.current_over_number ?? 1;
  const upcomingOver = Math.min(20, currentOverNumber + 1);

  const [selectedBucket, setSelectedBucket] = useState<PredictionBucket | null>(null);
  const [targetOver, setTargetOver] = useState<number>(upcomingOver);
  const [serverLockedOvers, setServerLockedOvers] = useState<Record<string, boolean>>({});
  const [feedback, setFeedback] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  useEffect(() => {
    setTargetOver((prev) => (prev < upcomingOver ? upcomingOver : prev));
  }, [upcomingOver]);

  const myPredictions = useQuery({
    queryKey: ["match", match.id, "predictions", "me", user?.id],
    queryFn: () => matchApi.myPredictions(match.id),
    enabled: Boolean(user),
  });

  const existingForTarget = myPredictions.data?.find(
    (p) => p.innings === currentInnings && p.over === targetOver,
  );
  const overKey = `${currentInnings}:${targetOver}`;
  const isLocked = Boolean(serverLockedOvers[overKey]) || Boolean(existingForTarget);

  const submitMutation = useMutation({
    mutationFn: async (bucket: PredictionBucket) =>
      matchApi.submitPrediction(match.id, {
        innings: currentInnings,
        over: targetOver,
        bucket,
      }),
    onSuccess: (created) => {
      setFeedback({
        kind: "success",
        text: `Submitted ${created.bucket} for Inn ${created.innings}, Over ${created.over}.`,
      });
      setSelectedBucket(created.bucket);
      void queryClient.invalidateQueries({
        queryKey: ["match", match.id, "predictions", "me", user?.id],
      });
    },
    onError: (error: unknown) => {
      if (error instanceof ApiError) {
        if (error.status === 409) {
          setServerLockedOvers((prev) => ({ ...prev, [overKey]: true }));
        }
        setFeedback({ kind: "error", text: error.detail });
      } else {
        setFeedback({
          kind: "error",
          text: "Could not submit prediction. Please try again.",
        });
      }
    },
  });

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!selectedBucket || isLocked) return;
    setFeedback(null);
    submitMutation.mutate(selectedBucket);
  };

  return (
    <section
      id="predictions"
      aria-label="Over predictions"
      className="scroll-mt-20 rounded-md border border-line bg-surface"
    >
      <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
        <div>
          <h2 className="text-xs font-bold uppercase tracking-wider text-fg">
            Over Prediction
          </h2>
          <p className="text-[11px] text-fg-muted">
            Exact 10 pts · Adjacent 3 pts
          </p>
        </div>
        <span className="text-xs font-semibold tabular-nums text-fg-secondary">
          Inn {currentInnings} · Ov {targetOver}
        </span>
      </header>

      <div className="p-4">
        {!user ? (
          <div className="space-y-3 text-center">
            <p className="text-xs text-fg-secondary">
              Log in as a fan to submit over predictions.
            </p>
            <div className="flex justify-center gap-2">
              <Link
                href="/login"
                className="rounded bg-accent px-3 py-1.5 text-xs font-semibold text-accent-fg hover:bg-accent-hover"
              >
                Log in
              </Link>
              <Link
                href="/signup"
                className="rounded border border-line px-3 py-1.5 text-xs font-medium text-fg hover:bg-subtle"
              >
                Sign up
              </Link>
            </div>
          </div>
        ) : user.role !== "fan" ? (
          <p className="rounded border border-warn/30 bg-warn-subtle px-3 py-2 text-xs text-warn">
            Admin accounts cannot submit fan predictions.
          </p>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-3">
            <div className="flex items-center justify-between gap-3">
              <label
                htmlFor="prediction-over-select"
                className="text-xs font-medium text-fg-secondary"
              >
                Target over
              </label>
              <select
                id="prediction-over-select"
                value={targetOver}
                onChange={(e) => {
                  setTargetOver(Number(e.target.value));
                  setFeedback(null);
                }}
                className="rounded border border-line-strong bg-surface px-2 py-1 text-xs font-semibold tabular-nums text-fg"
              >
                {Array.from({ length: 20 }, (_, i) => i + 1).map((overNum) => (
                  <option key={overNum} value={overNum}>
                    Over {overNum}
                  </option>
                ))}
              </select>
            </div>

            <fieldset disabled={isLocked || submitMutation.isPending}>
              <legend className="sr-only">Runs prediction bucket</legend>
              <div className="grid grid-cols-3 gap-1.5">
                {BUCKETS.map((bucket) => {
                  const active =
                    (existingForTarget?.bucket ?? selectedBucket) === bucket.value;
                  return (
                    <button
                      key={bucket.value}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setSelectedBucket(bucket.value)}
                      className={`rounded border px-2 py-2 text-center text-xs font-semibold tabular-nums transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${
                        active
                          ? "border-accent bg-accent-subtle text-accent"
                          : "border-line bg-surface text-fg-secondary hover:border-line-strong hover:text-fg"
                      }`}
                    >
                      {bucket.label}
                    </button>
                  );
                })}
              </div>
            </fieldset>

            <button
              type="submit"
              disabled={!selectedBucket || isLocked || submitMutation.isPending}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded bg-accent px-3 py-2 text-xs font-semibold text-accent-fg transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:bg-subtle disabled:text-fg-muted"
            >
              {isLocked && <Lock className="h-3.5 w-3.5" aria-hidden="true" />}
              <span>
                {isLocked
                  ? existingForTarget
                    ? `Submitted (${existingForTarget.bucket})`
                    : "Over Locked"
                  : submitMutation.isPending
                    ? "Submitting…"
                    : "Submit Prediction"}
              </span>
            </button>

            {feedback && (
              <p
                role={feedback.kind === "error" ? "alert" : "status"}
                aria-live="polite"
                className={`rounded border px-2.5 py-1.5 text-xs ${
                  feedback.kind === "success"
                    ? "border-accent/30 bg-accent-subtle text-accent"
                    : "border-danger/30 bg-danger-subtle text-danger"
                }`}
              >
                {feedback.text}
              </p>
            )}
          </form>
        )}

        {user && myPredictions.data && myPredictions.data.length > 0 && (
          <div className="mt-4 border-t border-line pt-3">
            <h3 className="text-[11px] font-semibold uppercase tracking-wider text-fg-muted">
              Your picks
            </h3>
            <ul className="mt-2 max-h-40 divide-y divide-line overflow-y-auto text-xs">
              {myPredictions.data.map((pred) => (
                <li
                  key={pred.id}
                  className="flex items-center justify-between py-1.5"
                >
                  <span className="tabular-nums text-fg-secondary">
                    Inn {pred.innings} · Ov {pred.over} ·{" "}
                    <strong className="font-semibold text-fg">
                      {pred.bucket}
                    </strong>
                  </span>
                  <span
                    className={`font-semibold tabular-nums ${
                      pred.points === 10
                        ? "text-accent"
                        : pred.points === 3
                          ? "text-warn"
                          : "text-fg-muted"
                    }`}
                  >
                    {pred.points} pts
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}
