import { API_URL } from "./config";
import type {
  AskMatchResponse,
  AuthResponse,
  BallsResponse,
  ChatMessageRecord,
  InningsSummaryRecord,
  LeaderboardEntry,
  LiveCricketFeedResponse,
  MatchSummary,
  PredictionCreateRequest,
  PredictionRecord,
  SimulateResponse,
  User,
  VapidPublicKeyResponse,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function extractErrorDetail(payload: unknown, fallbackStatus: number): string {
  if (typeof payload === "object" && payload !== null && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0];
      if (typeof first === "object" && first !== null && "msg" in first) {
        return String((first as { msg: unknown }).msg);
      }
    }
  }
  return `Request failed (${fallbackStatus})`;
}

async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...options,
      headers,
      credentials: "include",
      cache: "no-store",
    });
  } catch {
    throw new ApiError(
      0,
      "Unable to reach the server. Please check your connection.",
    );
  }

  const contentType = response.headers.get("content-type") ?? "";
  const isJson = contentType.includes("application/json");
  const body: unknown = isJson ? await response.json().catch(() => null) : null;

  if (!response.ok) {
    throw new ApiError(
      response.status,
      extractErrorDetail(body, response.status),
    );
  }

  return body as T;
}

/* Auth endpoints — session persists via secure HttpOnly cookie; JWT is never stored in localStorage */
export const authApi = {
  signup(payload: { email: string; password: string; name: string }) {
    return request<AuthResponse>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  login(payload: { email: string; password: string }) {
    return request<AuthResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
  logout() {
    return request<{ status: string }>("/api/auth/logout", {
      method: "POST",
    });
  },
  me() {
    return request<User>("/api/auth/me");
  },
};

/* Match & realtime domain endpoints */
export const matchApi = {
  list() {
    return request<MatchSummary[]>("/api/matches");
  },
  balls(matchId: string, since = 0, limit?: number) {
    const params = new URLSearchParams({ since: String(Math.max(0, since)) });
    if (limit !== undefined) {
      params.set("limit", String(limit));
    }
    return request<BallsResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/balls?${params.toString()}`,
    );
  },
  leaderboard(matchId: string) {
    return request<LeaderboardEntry[]>(
      `/api/matches/${encodeURIComponent(matchId)}/leaderboard`,
    );
  },
  myPredictions(matchId: string) {
    return request<PredictionRecord[]>(
      `/api/matches/${encodeURIComponent(matchId)}/predictions/me`,
    );
  },
  submitPrediction(matchId: string, payload: PredictionCreateRequest) {
    return request<PredictionRecord>(
      `/api/matches/${encodeURIComponent(matchId)}/predictions`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },
  chatHistory(matchId: string, limit = 50) {
    return request<ChatMessageRecord[]>(
      `/api/matches/${encodeURIComponent(matchId)}/chat?limit=${limit}`,
    );
  },
  postChat(matchId: string, text: string) {
    return request<ChatMessageRecord>(
      `/api/matches/${encodeURIComponent(matchId)}/chat`,
      {
        method: "POST",
        body: JSON.stringify({ text }),
      },
    );
  },
  ask(matchId: string, question: string) {
    return request<AskMatchResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/ask`,
      {
        method: "POST",
        body: JSON.stringify({ question }),
      },
    );
  },
  simulate(
    matchId: string,
    action: "step" | "start" | "stop" | "status" = "step",
  ) {
    return request<SimulateResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/simulate`,
      {
        method: "POST",
        body: JSON.stringify({ action }),
      },
    );
  },
  vapidPublicKey(matchId: string) {
    return request<VapidPublicKeyResponse>(
      `/api/matches/${encodeURIComponent(matchId)}/push/vapid-public-key`,
    );
  },
  subscribePush(
    matchId: string,
    payload: { endpoint: string; keys: { p256dh: string; auth: string } },
  ) {
    return request<{ id: string; match_id: string; endpoint: string }>(
      `/api/matches/${encodeURIComponent(matchId)}/push/subscribe`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },
  unsubscribePush(matchId: string, endpoint: string) {
    return request<{ removed: boolean }>(
      `/api/matches/${encodeURIComponent(matchId)}/push/subscribe`,
      {
        method: "DELETE",
        body: JSON.stringify({ endpoint }),
      },
    );
  },
  summaries(matchId: string) {
    return request<InningsSummaryRecord[]>(
      `/api/matches/${encodeURIComponent(matchId)}/summaries`,
    );
  },
  generateSummaries(matchId: string) {
    return request<InningsSummaryRecord[]>(
      `/api/matches/${encodeURIComponent(matchId)}/summaries`,
      { method: "POST" },
    );
  },
};

/* Quota-guarded real-world live cricket scores (CricAPI via backend cache) */
export const liveCricketApi = {
  matches(limit = 6) {
    return request<LiveCricketFeedResponse>(
      `/api/live-cricket/matches?limit=${limit}`,
    );
  },
  sync(limit = 6) {
    return request<LiveCricketFeedResponse>(
      `/api/live-cricket/sync?limit=${limit}`,
      { method: "POST" },
    );
  },
};
