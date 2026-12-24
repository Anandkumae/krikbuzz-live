export type UserRole = "fan" | "admin";

export interface User {
  id: string;
  email: string;
  name: string;
  role: UserRole;
}

export interface AuthResponse {
  token: string;
  user: User;
}

export interface BatterStatistics {
  batter: string;
  runs: number;
  balls_faced: number;
  fours: number;
  sixes: number;
}

export interface BowlerStatistics {
  bowler: string;
  runs_conceded: number;
  legal_balls: number;
  wickets: number;
}

export interface InningsScorecard {
  innings_number: number;
  cycle_number: number;
  batting_team: string;
  bowling_team: string;
  runs: number;
  wickets: number;
  legal_balls: number;
  overs: string;
  run_rate: number;
  extras: number;
  extras_by_type: Record<string, number>;
  current_over_number: number;
  current_over_runs: number;
  batters: BatterStatistics[];
  bowlers: BowlerStatistics[];
}

export interface MatchSummary {
  id: string;
  name: string;
  team_a: string;
  team_b: string;
  status: string;
  current_innings: number | null;
  current_cycle: number;
  score: InningsScorecard | null;
  created_at: string;
}

export interface BallRecord {
  type: "ball";
  id: string;
  match_id: string;
  innings_id: string;
  innings_number: number;
  cycle_number: number;
  seq: number;
  over_number: number;
  ball_number: number;
  batter: string;
  bowler: string;
  batter_runs: number;
  extras: number;
  total_runs: number;
  extra_type: string | null;
  is_legal: boolean;
  is_wicket: boolean;
  dismissal_type: string | null;
  commentary: string | null;
  created_at: string;
}

export interface BallsResponse {
  balls: BallRecord[];
}

export type PredictionBucket = "0-5" | "6-10" | "11+";

export interface PredictionCreateRequest {
  innings: number;
  over: number;
  bucket: PredictionBucket;
}

export interface PredictionRecord {
  id: string;
  innings: number;
  over: number;
  bucket: PredictionBucket;
  points: number;
  created_at: string;
}

export interface LeaderboardEntry {
  rank: number;
  user_id: string;
  display_name: string;
  total_points: number;
  correct_predictions: number;
  total_predictions: number;
}

export interface ChatMessageRecord {
  id: string;
  user_id: string;
  match_id: string;
  text: string;
  moderation_status: string;
  created_at: string;
}

export interface ChatMessageEventPayload {
  id: string;
  user_id: string;
  name: string;
  text: string;
  created_at: string;
}

export interface AskMatchResponse {
  answer: string;
}

export interface SimulateResponse {
  match_id: string;
  action: "step" | "start" | "stop" | "status";
  status: "completed" | "started" | "stopped" | "idle" | "running";
  seq: number | null;
  ball: BallRecord | null;
  message: string;
}

export interface InningsSummaryRecord {
  id: string;
  match_id: string;
  innings_id: string;
  innings_number: number;
  cycle_number: number;
  batting_team: string;
  bowling_team: string;
  score_line: string;
  highlights: string[];
  source: "ai" | "fallback";
  model: string | null;
  created_at: string;
}

export interface VapidPublicKeyResponse {
  public_key: string | null;
}

export interface LiveCricketMatch {
  id: string;
  series: string;
  match_type: string;
  match_state: "live" | "fixture" | "result";
  status: string;
  team_1: string;
  team_2: string;
  team_1_score: string;
  team_2_score: string;
  team_1_img: string | null;
  team_2_img: string | null;
  date_time_gmt: string | null;
}

export interface LiveCricketQuota {
  configured: boolean;
  hits_today: number;
  daily_limit: number;
  hits_limit: number;
  remaining_safe_hits: number;
  cache_ttl_seconds: number;
  cooldown_seconds: number;
  quota_exhausted: boolean;
  next_sync_at: string | null;
}

export interface LiveCricketFeedResponse {
  matches: LiveCricketMatch[];
  quota: LiveCricketQuota;
  fetched_at: string | null;
  from_cache: boolean;
  is_stale: boolean;
  message: string | null;
}

/* WebSocket event frames */
export interface WsBallEvent {
  type: "ball";
  seq: number;
  matchId: string;
  innings: number;
  over: number;
  ball: number;
  runs: number;
  wicket: boolean;
  timestamp: string;
}

export interface WsLeaderboardEvent {
  type: "leaderboard";
  eventId: string;
  matchId: string;
  seq: number;
  leaderboard: LeaderboardEntry[];
}

export interface WsCommentaryEvent {
  type: "commentary";
  eventId: string;
  matchId: string;
  ballId: string;
  seq: number;
  innings: number;
  over: number;
  ball: number;
  commentary: string;
  source: "ai" | "fallback";
  timestamp: string;
}

export interface WsChatEvent {
  type: "chat";
  message: ChatMessageEventPayload;
}

export interface WsReadyEvent {
  type: "ready";
  seq: number;
}

export interface WsPingEvent {
  type: "ping";
  timestamp: number;
}

export type WsIncomingEvent =
  | WsBallEvent
  | WsLeaderboardEvent
  | WsCommentaryEvent
  | WsChatEvent
  | WsReadyEvent
  | WsPingEvent;

export type ConnectionStatus =
  | "connecting"
  | "live"
  | "reconnecting"
  | "offline"
  | "error";
