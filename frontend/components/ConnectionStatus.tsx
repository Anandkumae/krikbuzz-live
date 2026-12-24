import { Radio, WifiOff } from "lucide-react";
import type { ConnectionStatus as WsStatus } from "@/lib/types";

const STATUS_META: Record<
  WsStatus,
  { label: string; dot: string; text: string; bg: string }
> = {
  live: {
    label: "Live",
    dot: "bg-live animate-live-dot",
    text: "text-live",
    bg: "border-live/30 bg-live-subtle",
  },
  connecting: {
    label: "Connecting",
    dot: "bg-warn animate-pulse",
    text: "text-warn",
    bg: "border-warn/30 bg-warn-subtle",
  },
  reconnecting: {
    label: "Reconnecting",
    dot: "bg-warn animate-pulse",
    text: "text-warn",
    bg: "border-warn/30 bg-warn-subtle",
  },
  offline: {
    label: "Offline",
    dot: "bg-fg-muted",
    text: "text-fg-secondary",
    bg: "border-line bg-subtle",
  },
  error: {
    label: "Disconnected",
    dot: "bg-danger",
    text: "text-danger",
    bg: "border-danger/30 bg-danger-subtle",
  },
};

export function ConnectionStatus({
  status,
  compact = false,
}: {
  status: WsStatus;
  compact?: boolean;
}) {
  const meta = STATUS_META[status];
  return (
    <span
      role="status"
      aria-live="polite"
      className={`inline-flex items-center gap-1.5 rounded border font-semibold uppercase tracking-wider ${
        compact ? "px-1.5 py-0.5 text-[10px]" : "px-2 py-0.5 text-[11px]"
      } ${meta.bg} ${meta.text}`}
    >
      {status === "offline" || status === "error" ? (
        <WifiOff className="h-3 w-3" aria-hidden="true" />
      ) : status === "live" ? (
        <Radio className="h-3 w-3 animate-live-dot" aria-hidden="true" />
      ) : (
        <span className={`h-1.5 w-1.5 rounded-full ${meta.dot}`} aria-hidden="true" />
      )}
      <span>{meta.label}</span>
    </span>
  );
}
