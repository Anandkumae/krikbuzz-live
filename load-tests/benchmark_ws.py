"""Repeatable 50-client WebSocket fan-out benchmark for Krikbuzz Live.

Spawns N real WebSocket clients connected to the live FastAPI API, generates B
deliveries sequentially through the real Simulator (PostgreSQL + transactional
outbox + Redis Pub/Sub), verifies contiguous sequence delivery with zero gaps
and zero duplicates, verifies reconnection replay, and prints exact latency
percentiles (avg, p95, p99, max).

Usage (from backend/ using the backend virtualenv):
    python ../load-tests/benchmark_ws.py --clients 50 --balls 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import sys
import time
from pathlib import Path
from uuid import uuid4

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import delete  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import AsyncSessionLocal, engine  # noqa: E402
from app.models.ball import Ball  # noqa: E402
from app.models.ball_outbox import BallOutbox  # noqa: E402
from app.models.innings import Innings  # noqa: E402
from app.models.leaderboard_outbox import LeaderboardOutbox  # noqa: E402
from app.models.match import Match  # noqa: E402
from app.models.over_result import OverResult  # noqa: E402
from app.simulator.engine import Simulator  # noqa: E402
from app.simulator.teams import TEAM_A, TEAM_B  # noqa: E402
from app.tests.realtime_helpers import open_ready_socket, running_api  # noqa: E402


def percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    rank = math.ceil((pct / 100.0) * len(sorted_values)) - 1
    rank = max(0, min(len(sorted_values) - 1, rank))
    return sorted_values[rank]


async def _cleanup_match(match_id) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(
                delete(LeaderboardOutbox).where(LeaderboardOutbox.match_id == match_id)
            )
            await session.execute(
                delete(BallOutbox).where(BallOutbox.match_id == match_id)
            )
            await session.execute(
                delete(OverResult).where(OverResult.match_id == match_id)
            )
            await session.execute(delete(Ball).where(Ball.match_id == match_id))
            await session.execute(delete(Innings).where(Innings.match_id == match_id))
            await session.execute(delete(Match).where(Match.id == match_id))


async def run_benchmark(num_clients: int, num_balls: int) -> dict[str, object]:
    # Ensure benchmark does not hit live external Gemini API
    settings.ai_commentary_worker_enabled = False
    settings.gemini_api_key = None

    slug = f"bench-{uuid4().hex[:8]}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Benchmark Match",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                status="live",
                current_innings=1,
                current_cycle=1,
            )
            session.add(match)
            await session.flush()
            innings = Innings(
                match_id=match.id,
                innings_number=1,
                cycle_number=1,
                batting_team=TEAM_A.name,
                bowling_team=TEAM_B.name,
                status="in_progress",
            )
            session.add(innings)
            await session.flush()
            match_id = match.id

    latencies_ms: list[float] = []
    missing_events = 0
    duplicate_events = 0
    total_events = 0
    replay_ok = False
    expected_seqs: list[int] = []

    try:
        async with running_api() as base_url:
            clients = await asyncio.gather(
                *(
                    open_ready_socket(base_url, match_identifier=slug, since=0)
                    for _ in range(num_clients)
                )
            )
            received_seqs: list[list[int]] = [[] for _ in range(num_clients)]
            simulator = Simulator(match_slug=slug, max_overs=20)

            try:
                for _ in range(num_balls):
                    started_ns = time.perf_counter_ns()
                    ball_event = await simulator.tick_once()
                    expected_seqs.append(ball_event.seq)

                    async def _await_ball(idx: int) -> tuple[int, int, float]:
                        ws = clients[idx]
                        while True:
                            raw = await ws.recv()
                            msg = json.loads(raw)
                            if msg.get("type") == "ping":
                                await ws.send(json.dumps({"type": "pong"}))
                            elif msg.get("type") == "ball":
                                elapsed_ms = (time.perf_counter_ns() - started_ns) / 1_000_000.0
                                return idx, int(msg["seq"]), elapsed_ms

                    results = await asyncio.wait_for(
                        asyncio.gather(*(_await_ball(i) for i in range(num_clients))),
                        timeout=5.0,
                    )
                    for idx, seq, elapsed_ms in results:
                        total_events += 1
                        if seq in received_seqs[idx]:
                            duplicate_events += 1
                        received_seqs[idx].append(seq)
                        latencies_ms.append(elapsed_ms)

                # Verify no missing or out-of-order sequences across every client
                for seqs in received_seqs:
                    if seqs != expected_seqs:
                        missing_events += len(set(expected_seqs) - set(seqs))
                        if len(seqs) > len(set(seqs)):
                            duplicate_events += len(seqs) - len(set(seqs))

                # Verify reconnection replay recovers missed events from mid-stream seq
                mid_seq = expected_seqs[len(expected_seqs) // 2]
                expected_replay = [s for s in expected_seqs if s > mid_seq]
                replay_ws = await connect(
                    f"{base_url}/ws?matchId={slug}&since={mid_seq}",
                    open_timeout=5,
                    close_timeout=1,
                )
                try:
                    replayed: list[int] = []
                    while True:
                        msg = json.loads(await asyncio.wait_for(replay_ws.recv(), timeout=5))
                        if msg.get("type") == "ball":
                            replayed.append(int(msg["seq"]))
                        elif msg.get("type") == "ready":
                            break
                    replay_ok = replayed == expected_replay
                finally:
                    await replay_ws.close()
            finally:
                await asyncio.gather(*(c.close() for c in clients), return_exceptions=True)
    finally:
        await _cleanup_match(match_id)
        await engine.dispose()

    sorted_lat = sorted(latencies_ms)
    return {
        "clients": num_clients,
        "balls": num_balls,
        "total_events": total_events,
        "expected_events": num_clients * num_balls,
        "avg_ms": round(statistics.fmean(sorted_lat), 2) if sorted_lat else 0.0,
        "p95_ms": round(percentile(sorted_lat, 95), 2),
        "p99_ms": round(percentile(sorted_lat, 99), 2),
        "max_ms": round(max(sorted_lat), 2) if sorted_lat else 0.0,
        "missing_events": missing_events,
        "duplicate_events": duplicate_events,
        "replay_ok": replay_ok,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--clients", type=int, default=50)
    parser.add_argument("--balls", type=int, default=5)
    args = parser.parse_args()

    result = asyncio.run(run_benchmark(args.clients, args.balls))
    print(json.dumps(result, indent=2))
    if (
        result["missing_events"] != 0
        or result["duplicate_events"] != 0
        or not result["replay_ok"]
        or float(result["max_ms"]) >= 1000.0
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
