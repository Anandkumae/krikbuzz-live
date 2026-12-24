"use client";

import { Bell, BellOff } from "lucide-react";
import { useEffect, useState } from "react";
import { matchApi } from "@/lib/api";

function urlBase64ToUint8Array(base64String: string): Uint8Array<ArrayBuffer> {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = window.atob(base64);
  const buffer = new ArrayBuffer(raw.length);
  const output = new Uint8Array(buffer);
  for (let i = 0; i < raw.length; i += 1) {
    output[i] = raw.charCodeAt(i);
  }
  return output;
}

export function WicketNotificationToggle({
  matchId,
  enabled,
  onToggle,
}: {
  matchId: string;
  enabled: boolean;
  onToggle: (next: boolean) => void;
}) {
  const [supported, setSupported] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    setSupported(typeof window !== "undefined" && "Notification" in window);
  }, []);

  if (!supported) {
    return null;
  }

  const handleClick = async () => {
    setNotice(null);
    if (enabled) {
      setBusy(true);
      try {
        if ("serviceWorker" in navigator) {
          const reg = await navigator.serviceWorker.getRegistration("/sw.js");
          const sub = await reg?.pushManager.getSubscription();
          if (sub) {
            await matchApi.unsubscribePush(matchId, sub.endpoint).catch(() => {});
            await sub.unsubscribe().catch(() => {});
          }
        }
        onToggle(false);
      } finally {
        setBusy(false);
      }
      return;
    }

    setBusy(true);
    try {
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        setNotice("Alerts blocked by browser");
        return;
      }

      if ("serviceWorker" in navigator && "PushManager" in window) {
        try {
          const { public_key: vapidKey } = await matchApi.vapidPublicKey(matchId);
          if (vapidKey) {
            const reg = await navigator.serviceWorker.ready;
            const sub = await reg.pushManager.subscribe({
              userVisibleOnly: true,
              applicationServerKey: urlBase64ToUint8Array(vapidKey),
            });
            const json = sub.toJSON();
            if (json.endpoint && json.keys?.p256dh && json.keys?.auth) {
              await matchApi.subscribePush(matchId, {
                endpoint: json.endpoint,
                keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
              });
            }
          }
        } catch {
          // Graceful fallback to live browser Notification API
        }
      }

      onToggle(true);
    } catch {
      setNotice("Could not enable alerts");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex items-center gap-2">
      <button
        type="button"
        onClick={handleClick}
        disabled={busy}
        aria-pressed={enabled}
        className={`inline-flex h-7 items-center gap-1.5 rounded border px-2 text-xs font-medium transition-colors disabled:opacity-50 ${
          enabled
            ? "border-accent/40 bg-accent-subtle text-accent"
            : "border-line bg-surface text-fg-secondary hover:border-line-strong hover:text-fg"
        }`}
      >
        {enabled ? (
          <Bell className="h-3.5 w-3.5" aria-hidden="true" />
        ) : (
          <BellOff className="h-3.5 w-3.5" aria-hidden="true" />
        )}
        <span className="hidden sm:inline">
          {enabled ? "Alerts on" : "Wicket alerts"}
        </span>
      </button>
      {notice && (
        <span role="status" className="text-[11px] text-warn">
          {notice}
        </span>
      )}
    </div>
  );
}
