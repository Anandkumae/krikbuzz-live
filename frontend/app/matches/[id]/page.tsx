"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  FileText,
  type LucideIcon,
  MessageSquare,
  Sparkles,
  Target,
  Trophy,
  WifiOff,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AskMatchPanel } from "@/components/AskMatchPanel";
import {
  BallCommentaryFeed,
  type CommentaryMeta,
} from "@/components/BallCommentaryFeed";
import { FanChatPanel } from "@/components/FanChatPanel";
import { InningsSummaryCard } from "@/components/InningsSummaryCard";
import { LeaderboardTable } from "@/components/LeaderboardTable";
import { LiveScoreboard } from "@/components/LiveScoreboard";
import { MatchHeader } from "@/components/MatchHeader";
import { PredictionPanel } from "@/components/PredictionPanel";
import { useMatchWebSocket } from "@/hooks/useMatchWebSocket";
import { ApiError, matchApi } from "@/lib/api";
import {
  loadOfflineScorecard,
  saveOfflineScorecard,
  type OfflineScorecardSnapshot,
} from "@/lib/offlineScorecard";
import type {
  BallRecord,
  ChatMessageEventPayload,
  LeaderboardEntry,
  WsBallEvent,
  WsChatEvent,
  WsCommentaryEvent,
  WsLeaderboardEvent,
} from "@/lib/types";
import { useAuthStore } from "@/stores/authStore";

type MobileTab = "commentary" | "predictions" | "leaderboard" | "chat" | "ask";

const MOBILE_TABS: {
  id: MobileTab;
  label: string;
  icon: LucideIcon;
}[] = [
  { id: "commentary", label: "Feed", icon: FileText },
  { id: "predictions", label: "Predict", icon: Target },
  { id: "leaderboard", label: "Ranks", icon: Trophy },
  { id: "chat", label: "Chat", icon: MessageSquare },
  { id: "ask", label: "Ask", icon: Sparkles },
];

export default function MatchCentrePage() {
  const params = useParams<{ id: string }>();
  const matchId = decodeURIComponent(params.id ?? "demo");
  const queryClient = useQueryClient();
  const user = useAuthStore((state) => state.user);

  const [activeTab, setActiveTab] = useState<MobileTab>("commentary");
  const [flashKey, setFlashKey] = useState(0);
  const [commentaryMap, setCommentaryMap] = useState<Record<number, CommentaryMeta>>({});
  const [liveChatMessages, setLiveChatMessages] = useState<ChatMessageEventPayload[]>([]);
  const [simFeedback, setSimFeedback] = useState<string | null>(null);
  const [wicketAlertsEnabled, setWicketAlertsEnabled] = useState(false);
  const [offlineSnapshot, setOfflineSnapshot] = useState<OfflineScorecardSnapshot | null>(null);
  const highestBallSeqRef = useRef(0);
  const notifiedWicketSeqsRef = useRef<Set<number>>(new Set());

  useEffect(() => {
    setCommentaryMap({});
    setLiveChatMessages([]);
    setSimFeedback(null);
    highestBallSeqRef.current = 0;
    notifiedWicketSeqsRef.current.clear();
    let active = true;
    void loadOfflineScorecard(matchId).then((snap) => {
      if (active) setOfflineSnapshot(snap);
    });
    return () => {
      active = false;
    };
  }, [matchId]);

  const matchesQuery = useQuery({
    queryKey: ["matches"],
    queryFn: () => matchApi.list(),
  });

  const ballsQuery = useQuery({
    queryKey: ["match", matchId, "balls"],
    queryFn: () => matchApi.balls(matchId, 0),
  });

  const leaderboardQuery = useQuery({
    queryKey: ["match", matchId, "leaderboard"],
    queryFn: () => matchApi.leaderboard(matchId),
  });

  const chatHistoryQuery = useQuery({
    queryKey: ["match", matchId, "chat"],
    queryFn: () => matchApi.chatHistory(matchId, 50),
  });

  useEffect(() => {
    const balls = ballsQuery.data?.balls;
    if (balls && balls.length > 0) {
      highestBallSeqRef.current = Math.max(
        highestBallSeqRef.current,
        balls[balls.length - 1].seq,
      );
    }
  }, [ballsQuery.data]);

  const mergeMissingBalls = useCallback(async () => {
    const since = highestBallSeqRef.current;
    const response = await matchApi.balls(matchId, since);
    if (response.balls.length === 0) return;

    highestBallSeqRef.current = Math.max(
      highestBallSeqRef.current,
      response.balls[response.balls.length - 1].seq,
    );
    queryClient.setQueryData<{ balls: BallRecord[] }>(
      ["match", matchId, "balls"],
      (old) => {
        const existing = old?.balls ?? [];
        const bySeq = new Map<number, BallRecord>();
        for (const b of existing) bySeq.set(b.seq, b);
        for (const b of response.balls) bySeq.set(b.seq, b);
        return {
          balls: Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq),
        };
      },
    );
  }, [matchId, queryClient]);

  const handleBall = useCallback(
    async (event: WsBallEvent) => {
      await mergeMissingBalls();
      setFlashKey((k) => k + 1);
      if (
        event.wicket &&
        wicketAlertsEnabled &&
        typeof window !== "undefined" &&
        "Notification" in window &&
        Notification.permission === "granted" &&
        !notifiedWicketSeqsRef.current.has(event.seq)
      ) {
        notifiedWicketSeqsRef.current.add(event.seq);
        try {
          new Notification(`WICKET (${matchId})`, {
            body: `Wicket fell at ${event.over - 1}.${event.ball} (Innings ${event.innings})`,
            icon: "/icons/icon.svg",
            tag: `wicket-${matchId}-${event.seq}`,
          });
        } catch {
          // Non-fatal fallback
        }
      }
      void queryClient.invalidateQueries({ queryKey: ["matches"] });
      void queryClient.invalidateQueries({ queryKey: ["match", matchId, "summaries"] });
      if (user) {
        void queryClient.invalidateQueries({
          queryKey: ["match", matchId, "predictions", "me", user.id],
        });
      }
    },
    [mergeMissingBalls, queryClient, matchId, user, wicketAlertsEnabled],
  );

  const handleGapDetected = useCallback(async () => {
    await mergeMissingBalls();
  }, [mergeMissingBalls]);

  const handleLeaderboard = useCallback(
    (event: WsLeaderboardEvent) => {
      queryClient.setQueryData<LeaderboardEntry[]>(
        ["match", matchId, "leaderboard"],
        event.leaderboard,
      );
    },
    [matchId, queryClient],
  );

  const handleCommentary = useCallback((event: WsCommentaryEvent) => {
    setCommentaryMap((prev) => ({
      ...prev,
      [event.seq]: {
        source: event.source,
        text: event.commentary,
      },
    }));
  }, []);

  const handleChat = useCallback((event: WsChatEvent) => {
    setLiveChatMessages((prev) => {
      if (prev.some((m) => m.id === event.message.id)) {
        return prev;
      }
      return [...prev, event.message];
    });
  }, []);

  const { status: wsStatus, lastSeq } = useMatchWebSocket({
    matchId,
    onBall: handleBall,
    onGapDetected: handleGapDetected,
    onLeaderboard: handleLeaderboard,
    onCommentary: handleCommentary,
    onChat: handleChat,
  });

  const combinedChat = useMemo(() => {
    const map = new Map<string, ChatMessageEventPayload>();
    for (const msg of chatHistoryQuery.data ?? []) {
      map.set(msg.id, {
        id: msg.id,
        user_id: msg.user_id,
        name: user?.id === msg.user_id ? user.name : `Fan ${msg.user_id.slice(0, 6)}`,
        text: msg.text,
        created_at: msg.created_at,
      });
    }
    for (const msg of liveChatMessages) {
      map.set(msg.id, msg);
    }
    return Array.from(map.values()).sort((a, b) =>
      a.created_at.localeCompare(b.created_at),
    );
  }, [chatHistoryQuery.data, liveChatMessages, user]);

  const simMutation = useMutation({
    mutationFn: () => matchApi.simulate(matchId, "step"),
    onSuccess: (res) => {
      setSimFeedback(res.message);
    },
    onError: (error: unknown) => {
      setSimFeedback(
        error instanceof ApiError ? error.detail : "Simulator action failed.",
      );
    },
  });

  const liveMatch = matchesQuery.data?.find((m) => m.id === matchId);
  const showingOfflineSnapshot =
    !liveMatch && offlineSnapshot !== null && (matchesQuery.isError || wsStatus === "offline");
  const match = liveMatch ?? (showingOfflineSnapshot ? offlineSnapshot.match : undefined);
  const balls = ballsQuery.data?.balls ?? [];

  useEffect(() => {
    if (!liveMatch) return;
    const snapshot: OfflineScorecardSnapshot = {
      matchId,
      match: liveMatch,
      lastSeq: Math.max(highestBallSeqRef.current, lastSeq),
      savedAt: new Date().toISOString(),
    };
    setOfflineSnapshot(snapshot);
    void saveOfflineScorecard(snapshot);
  }, [liveMatch, matchId, lastSeq]);

  useEffect(() => {
    if (wsStatus === "live") {
      void mergeMissingBalls();
      void queryClient.invalidateQueries({ queryKey: ["matches"] });
    }
  }, [wsStatus, mergeMissingBalls, queryClient]);

  if (matchesQuery.isPending) {
    return (
      <main className="mx-auto max-w-[1400px] space-y-4 px-3 py-5 sm:px-5">
        <div className="h-36 animate-pulse rounded-md border border-line bg-surface" />
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="h-80 animate-pulse rounded-md bg-surface lg:col-span-8" />
          <div className="h-80 animate-pulse rounded-md bg-surface lg:col-span-4" />
        </div>
      </main>
    );
  }

  if (matchesQuery.isError && !showingOfflineSnapshot) {
    return (
      <main className="mx-auto max-w-md px-4 py-14 text-center">
        <div
          role="alert"
          className="rounded-md border border-danger/30 bg-danger-subtle p-6"
        >
          <h1 className="text-base font-bold text-danger">
            Could not load match centre
          </h1>
          <p className="mt-1.5 text-xs text-fg-secondary">
            {matchesQuery.error instanceof Error
              ? matchesQuery.error.message
              : "Please ensure the FastAPI backend is running."}
          </p>
          <button
            type="button"
            onClick={() => void matchesQuery.refetch()}
            className="mt-4 rounded border border-danger/40 px-4 py-1.5 text-xs font-semibold text-danger hover:bg-danger/10"
          >
            Retry
          </button>
        </div>
      </main>
    );
  }

  if (!match) {
    return (
      <main className="mx-auto max-w-md px-4 py-14 text-center">
        <div className="rounded-md border border-line bg-surface p-8">
          <h1 className="text-base font-bold text-fg">Match not found</h1>
          <p className="mt-1.5 text-xs text-fg-secondary">
            No match exists for identifier <code>{matchId}</code>.
          </p>
          <Link
            href="/"
            className="mt-4 inline-flex rounded bg-accent px-4 py-1.5 text-xs font-semibold text-accent-fg hover:bg-accent-hover"
          >
            Back to Matches
          </Link>
        </div>
      </main>
    );
  }

  return (
    <div className="pb-14 lg:pb-0">
      <MatchHeader
        match={match}
        connectionStatus={wsStatus}
        wicketAlertsEnabled={wicketAlertsEnabled}
        onToggleWicketAlerts={setWicketAlertsEnabled}
        isAdmin={user?.role === "admin"}
        simPending={simMutation.isPending}
        simFeedback={simFeedback}
        onSimulateBall={() => simMutation.mutate()}
      />

      <main className="mx-auto max-w-[1400px] space-y-4 px-3 py-4 sm:px-5">
        {(showingOfflineSnapshot || wsStatus === "offline") && offlineSnapshot && (
          <div
            role="status"
            aria-live="polite"
            className="flex items-center gap-2 rounded-md border border-warn/30 bg-warn-subtle px-3.5 py-2 text-xs text-warn"
          >
            <WifiOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              <strong>Offline snapshot (not live).</strong> Last synced at{" "}
              <span className="tabular-nums">
                {new Date(offlineSnapshot.savedAt).toLocaleTimeString()}
              </span>{" "}
              (seq #{offlineSnapshot.lastSeq}). Missing balls sync automatically on reconnect.
            </span>
          </div>
        )}

        <LiveScoreboard
          match={match}
          balls={balls}
          lastSeq={lastSeq}
          flashKey={flashKey}
        />

        {/* Mobile single-section view */}
        <div className="lg:hidden">
          {activeTab === "commentary" && (
            <div className="space-y-4">
              <BallCommentaryFeed
                balls={balls}
                commentaryMap={commentaryMap}
                isLoading={ballsQuery.isPending}
                errorMessage={
                  ballsQuery.isError ? "Could not load commentary." : null
                }
              />
              <InningsSummaryCard matchId={matchId} />
            </div>
          )}
          {activeTab === "predictions" && <PredictionPanel match={match} />}
          {activeTab === "leaderboard" && (
            <LeaderboardTable
              entries={leaderboardQuery.data ?? []}
              isLoading={leaderboardQuery.isPending}
              errorMessage={
                leaderboardQuery.isError ? "Could not load leaderboard." : null
              }
            />
          )}
          {activeTab === "chat" && (
            <FanChatPanel
              matchId={matchId}
              messages={combinedChat}
              isLoading={chatHistoryQuery.isPending}
              connectionStatus={wsStatus}
            />
          )}
          {activeTab === "ask" && <AskMatchPanel matchId={matchId} />}
        </div>

        {/* Desktop dense broadcast grid */}
        <div className="hidden gap-4 lg:grid lg:grid-cols-12">
          <div className="space-y-4 lg:col-span-7 xl:col-span-8">
            <BallCommentaryFeed
              balls={balls}
              commentaryMap={commentaryMap}
              isLoading={ballsQuery.isPending}
              errorMessage={
                ballsQuery.isError ? "Could not load commentary." : null
              }
            />
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
              <LeaderboardTable
                entries={leaderboardQuery.data ?? []}
                isLoading={leaderboardQuery.isPending}
                errorMessage={
                  leaderboardQuery.isError ? "Could not load leaderboard." : null
                }
              />
              <AskMatchPanel matchId={matchId} />
            </div>
            <InningsSummaryCard matchId={matchId} />
          </div>

          <aside className="space-y-4 lg:col-span-5 xl:col-span-4">
            <PredictionPanel match={match} />
            <FanChatPanel
              matchId={matchId}
              messages={combinedChat}
              isLoading={chatHistoryQuery.isPending}
              connectionStatus={wsStatus}
            />
          </aside>
        </div>
      </main>

      {/* Mobile fixed bottom navigation bar */}
      <nav
        aria-label="Match centre sections"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-line bg-surface lg:hidden"
      >
        <div className="grid grid-cols-5">
          {MOBILE_TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => setActiveTab(tab.id)}
                className={`flex flex-col items-center gap-0.5 py-2 text-[10px] font-semibold transition-colors ${
                  active ? "text-accent" : "text-fg-muted hover:text-fg"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
