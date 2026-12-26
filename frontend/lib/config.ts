const rawApiUrl =
  process.env.NEXT_PUBLIC_API_URL ??
  process.env.NEXT_PUBLIC_API_BASE_URL ??
  (process.env.NODE_ENV === "production"
    ? "https://krikbuzz-live-7wfb.onrender.com"
    : "http://localhost:8000");

export const API_URL = rawApiUrl.replace(/\/+$/, "");

const rawWsUrl =
  process.env.NEXT_PUBLIC_WS_URL ?? API_URL.replace(/^http/i, "ws");

export const WS_URL = rawWsUrl.replace(/\/+$/, "");

export function buildMatchWebSocketUrl(matchId: string, since: number): string {
  const safeSince = Number.isSafeInteger(since) && since >= 0 ? since : 0;
  const params = new URLSearchParams({
    matchId,
    since: String(safeSince),
  });
  return `${WS_URL}/ws?${params.toString()}`;
}
