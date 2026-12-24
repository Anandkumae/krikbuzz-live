"use client";

import { useMutation } from "@tanstack/react-query";
import { Send } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { ConnectionStatus } from "@/components/ConnectionStatus";
import { ApiError, matchApi } from "@/lib/api";
import type {
  ChatMessageEventPayload,
  ConnectionStatus as WsStatus,
} from "@/lib/types";
import { useAuthStore } from "@/stores/authStore";

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export function FanChatPanel({
  matchId,
  messages,
  isLoading,
  connectionStatus,
}: {
  matchId: string;
  messages: ChatMessageEventPayload[];
  isLoading: boolean;
  connectionStatus: WsStatus;
}) {
  const user = useAuthStore((state) => state.user);
  const [text, setText] = useState("");
  const [errorBanner, setErrorBanner] = useState<{
    kind: "rate_limit" | "moderation" | "error";
    message: string;
  } | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length]);

  const sendMutation = useMutation({
    mutationFn: (messageText: string) => matchApi.postChat(matchId, messageText),
    onSuccess: () => {
      setText("");
      setErrorBanner(null);
    },
    onError: (error: unknown) => {
      if (error instanceof ApiError) {
        if (error.status === 429) {
          setErrorBanner({
            kind: "rate_limit",
            message: "Rate limit reached (max 5 messages per 10 seconds).",
          });
        } else if (error.status === 422) {
          setErrorBanner({
            kind: "moderation",
            message: `Blocked by moderation: ${error.detail}`,
          });
        } else if (error.status === 503) {
          setErrorBanner({
            kind: "error",
            message:
              "Moderation unavailable. Your message was not posted.",
          });
        } else {
          setErrorBanner({ kind: "error", message: error.detail });
        }
      } else {
        setErrorBanner({
          kind: "error",
          message: "Failed to send message.",
        });
      }
    },
  });

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    const cleaned = text.trim();
    if (!cleaned || sendMutation.isPending) return;
    setErrorBanner(null);
    sendMutation.mutate(cleaned);
  };

  return (
    <section
      id="chat"
      aria-label="Live fan chat"
      className="flex h-[26rem] scroll-mt-20 flex-col rounded-md border border-line bg-surface"
    >
      <header className="flex items-center justify-between gap-2 border-b border-line px-4 py-2.5">
        <div>
          <h2 className="text-xs font-bold uppercase tracking-wider text-fg">
            Fan Chat
          </h2>
          <p className="text-[11px] text-fg-muted">Moderated · 5 msgs / 10s</p>
        </div>
        <ConnectionStatus status={connectionStatus} compact />
      </header>

      <div className="flex-1 divide-y divide-line/60 overflow-y-auto px-4" aria-live="off">
        {isLoading ? (
          <div className="space-y-2 py-4">
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-9 animate-pulse rounded bg-subtle" />
            ))}
          </div>
        ) : messages.length === 0 ? (
          <p className="py-12 text-center text-xs text-fg-muted">
            No approved messages yet.
          </p>
        ) : (
          messages.map((msg) => {
            const isMine = user?.id === msg.user_id;
            return (
              <div key={msg.id} className="py-2">
                <div className="flex items-baseline justify-between gap-2">
                  <span
                    className={`truncate text-xs font-semibold ${
                      isMine ? "text-accent" : "text-fg"
                    }`}
                  >
                    {msg.name}
                  </span>
                  <time
                    dateTime={msg.created_at}
                    className="shrink-0 text-[10px] tabular-nums text-fg-muted"
                  >
                    {formatTime(msg.created_at)}
                  </time>
                </div>
                <p className="mt-0.5 break-words text-[13px] leading-snug text-fg-secondary">
                  {msg.text}
                </p>
              </div>
            );
          })
        )}
        <div ref={endRef} />
      </div>

      <div className="border-t border-line p-3">
        {errorBanner && (
          <p
            role="alert"
            className={`mb-2 rounded border px-2.5 py-1.5 text-xs ${
              errorBanner.kind === "rate_limit"
                ? "border-warn/30 bg-warn-subtle text-warn"
                : "border-danger/30 bg-danger-subtle text-danger"
            }`}
          >
            {errorBanner.message}
          </p>
        )}

        {user ? (
          <form onSubmit={handleSubmit} className="flex gap-1.5">
            <label htmlFor="chat-message-input" className="sr-only">
              Chat message
            </label>
            <input
              id="chat-message-input"
              type="text"
              maxLength={2000}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Write a message…"
              className="min-w-0 flex-1 rounded border border-line-strong bg-surface px-2.5 py-1.5 text-xs text-fg placeholder:text-fg-muted focus:border-accent"
            />
            <button
              type="submit"
              disabled={!text.trim() || sendMutation.isPending}
              aria-label="Send chat message"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded bg-accent text-accent-fg transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:bg-subtle disabled:text-fg-muted"
            >
              <Send className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </form>
        ) : (
          <p className="text-center text-xs text-fg-muted">
            <Link
              href="/login"
              className="font-semibold text-accent hover:underline"
            >
              Log in
            </Link>{" "}
            to participate in chat.
          </p>
        )}
      </div>
    </section>
  );
}
