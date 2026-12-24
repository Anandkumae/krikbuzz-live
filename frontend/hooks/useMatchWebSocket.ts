"use client";

import { useEffect, useRef, useState } from "react";
import { buildMatchWebSocketUrl } from "@/lib/config";
import type {
  ConnectionStatus,
  WsBallEvent,
  WsChatEvent,
  WsCommentaryEvent,
  WsLeaderboardEvent,
} from "@/lib/types";

interface UseMatchWebSocketOptions {
  matchId: string;
  enabled?: boolean;
  onBall?: (event: WsBallEvent) => Promise<void> | void;
  onLeaderboard?: (event: WsLeaderboardEvent) => void;
  onCommentary?: (event: WsCommentaryEvent) => void;
  onChat?: (event: WsChatEvent) => void;
  onGapDetected?: (fromSeq: number, toSeq: number) => Promise<void> | void;
}

interface UseMatchWebSocketResult {
  status: ConnectionStatus;
  lastSeq: number;
  reconnectAttempt: number;
}

const MAX_RECONNECT_DELAY_MS = 10_000;
const BASE_RECONNECT_DELAY_MS = 500;

export function useMatchWebSocket({
  matchId,
  enabled = true,
  onBall,
  onLeaderboard,
  onCommentary,
  onChat,
  onGapDetected,
}: UseMatchWebSocketOptions): UseMatchWebSocketResult {
  const [status, setStatus] = useState<ConnectionStatus>("connecting");
  const [lastSeq, setLastSeq] = useState(0);
  const [reconnectAttempt, setReconnectAttempt] = useState(0);

  const lastSeqRef = useRef(0);
  const processingChainRef = useRef<Promise<void>>(Promise.resolve());
  const callbacksRef = useRef({
    onBall,
    onLeaderboard,
    onCommentary,
    onChat,
    onGapDetected,
  });

  useEffect(() => {
    callbacksRef.current = {
      onBall,
      onLeaderboard,
      onCommentary,
      onChat,
      onGapDetected,
    };
  }, [onBall, onLeaderboard, onCommentary, onChat, onGapDetected]);

  useEffect(() => {
    lastSeqRef.current = 0;
    setLastSeq(0);
    setReconnectAttempt(0);
    processingChainRef.current = Promise.resolve();
  }, [matchId]);

  useEffect(() => {
    if (!enabled || !matchId) {
      setStatus("offline");
      return;
    }

    let disposed = false;
    let socket: WebSocket | undefined;
    let reconnectTimer: number | undefined;
    let attempt = 0;

    const clearReconnectTimer = () => {
      if (reconnectTimer !== undefined) {
        window.clearTimeout(reconnectTimer);
        reconnectTimer = undefined;
      }
    };

    const scheduleReconnect = () => {
      if (disposed) return;
      if (typeof navigator !== "undefined" && !navigator.onLine) {
        setStatus("offline");
        return;
      }
      clearReconnectTimer();
      const delay = Math.min(
        BASE_RECONNECT_DELAY_MS * 2 ** attempt,
        MAX_RECONNECT_DELAY_MS,
      );
      attempt += 1;
      setReconnectAttempt(attempt);
      setStatus("reconnecting");
      reconnectTimer = window.setTimeout(connect, delay);
    };

    const enqueueBall = (event: WsBallEvent) => {
      processingChainRef.current = processingChainRef.current
        .then(async () => {
          if (disposed) return;
          const current = lastSeqRef.current;

          // Deduplicate repeated or older events strictly
          if (event.seq <= current) {
            return;
          }

          // Detect sequence gap and recover missed deliveries before advancing seq
          if (current > 0 && event.seq > current + 1) {
            await callbacksRef.current.onGapDetected?.(current, event.seq);
          }

          await callbacksRef.current.onBall?.(event);

          // Advance last processed sequence ONLY after handler succeeded
          if (!disposed && event.seq > lastSeqRef.current) {
            lastSeqRef.current = event.seq;
            setLastSeq(event.seq);
          }
        })
        .catch(() => {
          if (!disposed) {
            setStatus("error");
          }
        });
    };

    const connect = () => {
      if (disposed) return;
      if (typeof navigator !== "undefined" && !navigator.onLine) {
        setStatus("offline");
        return;
      }

      setStatus(attempt === 0 ? "connecting" : "reconnecting");
      const url = buildMatchWebSocketUrl(matchId, lastSeqRef.current);

      let ws: WebSocket;
      try {
        ws = new WebSocket(url);
      } catch {
        setStatus("error");
        scheduleReconnect();
        return;
      }
      socket = ws;

      ws.onopen = () => {
        if (disposed) {
          ws.close();
          return;
        }
        attempt = 0;
        setReconnectAttempt(0);
        setStatus("live");
      };

      ws.onmessage = (messageEvent) => {
        if (disposed) return;
        let parsed: unknown;
        try {
          parsed = JSON.parse(String(messageEvent.data));
        } catch {
          return;
        }
        if (typeof parsed !== "object" || parsed === null || !("type" in parsed)) {
          return;
        }
        const frame = parsed as { type: string };

        switch (frame.type) {
          case "ping":
            if (ws.readyState === WebSocket.OPEN) {
              ws.send(JSON.stringify({ type: "pong" }));
            }
            break;
          case "ready":
            setStatus("live");
            break;
          case "ball": {
            const ballEvent = parsed as WsBallEvent;
            if (
              typeof ballEvent.seq === "number" &&
              Number.isSafeInteger(ballEvent.seq) &&
              ballEvent.seq > 0
            ) {
              enqueueBall(ballEvent);
            }
            break;
          }
          case "leaderboard":
            callbacksRef.current.onLeaderboard?.(parsed as WsLeaderboardEvent);
            break;
          case "commentary":
            callbacksRef.current.onCommentary?.(parsed as WsCommentaryEvent);
            break;
          case "chat":
            callbacksRef.current.onChat?.(parsed as WsChatEvent);
            break;
          default:
            break;
        }
      };

      ws.onerror = () => {
        if (!disposed) {
          ws.close();
        }
      };

      ws.onclose = () => {
        if (disposed) return;
        scheduleReconnect();
      };
    };

    const handleOnline = () => {
      if (disposed) return;
      if (!socket || socket.readyState === WebSocket.CLOSED) {
        attempt = 0;
        connect();
      }
    };

    const handleOffline = () => {
      if (disposed) return;
      clearReconnectTimer();
      setStatus("offline");
      socket?.close();
    };

    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    connect();

    return () => {
      disposed = true;
      clearReconnectTimer();
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
      if (socket) {
        socket.onopen = null;
        socket.onmessage = null;
        socket.onerror = null;
        socket.onclose = null;
        socket.close();
      }
    };
  }, [matchId, enabled]);

  return { status, lastSeq, reconnectAttempt };
}
