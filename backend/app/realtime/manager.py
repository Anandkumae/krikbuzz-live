import asyncio
import logging
import time
from dataclasses import dataclass, field
from uuid import UUID

from fastapi import WebSocket
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.ball import Ball
from app.models.leaderboard_outbox import LeaderboardOutbox
from app.schemas.realtime import (
    RealtimeBallEvent,
    RealtimeChatEvent,
    RealtimeCommentaryEvent,
    RealtimeLeaderboardEvent,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True, eq=False)
class WebSocketClient:
    websocket: WebSocket
    match_identifier: str
    match_id: UUID
    last_seq: int
    queue: asyncio.Queue[int]
    leaderboard_queue: asyncio.Queue[RealtimeLeaderboardEvent]
    commentary_queue: asyncio.Queue[RealtimeCommentaryEvent] = field(
        default_factory=lambda: asyncio.Queue(maxsize=256)
    )
    chat_queue: asyncio.Queue[RealtimeChatEvent] = field(
        default_factory=lambda: asyncio.Queue(maxsize=256)
    )
    pending: set[int] = field(default_factory=set)
    pending_leaderboard_seqs: set[int] = field(default_factory=set)
    last_leaderboard_seq: int = 0
    replaying: bool = True
    high_water_mark: int | None = None
    last_pong_monotonic: float = field(default_factory=time.monotonic)
    invalid_message: asyncio.Event = field(default_factory=asyncio.Event)
    overflowed: asyncio.Event = field(default_factory=asyncio.Event)
    disconnected: asyncio.Event = field(default_factory=asyncio.Event)

    def enqueue(self, seq: int) -> None:
        if seq <= self.last_seq:
            return
        if (
            self.replaying
            and self.high_water_mark is not None
            and seq <= self.high_water_mark
        ):
            return
        if seq in self.pending:
            return
        if self.queue.full():
            self.overflowed.set()
            return
        self.pending.add(seq)
        self.queue.put_nowait(seq)

    def set_high_water_mark(self, seq: int) -> None:
        self.high_water_mark = seq
        retained: list[int] = []
        while not self.queue.empty():
            queued_seq = self.queue.get_nowait()
            self.pending.discard(queued_seq)
            if queued_seq > seq and queued_seq > self.last_seq:
                retained.append(queued_seq)
        for queued_seq in retained:
            self.pending.add(queued_seq)
            self.queue.put_nowait(queued_seq)

    def mark_delivered(self, seq: int) -> None:
        self.last_seq = seq
        self.pending = {pending_seq for pending_seq in self.pending if pending_seq > seq}

    def enqueue_leaderboard(self, event: RealtimeLeaderboardEvent) -> None:
        if (
            event.seq <= self.last_leaderboard_seq
            or event.seq in self.pending_leaderboard_seqs
        ):
            return
        if self.leaderboard_queue.full():
            self.overflowed.set()
            return
        self.pending_leaderboard_seqs.add(event.seq)
        self.leaderboard_queue.put_nowait(event)

    def mark_leaderboard_delivered(self, seq: int) -> None:
        self.last_leaderboard_seq = max(self.last_leaderboard_seq, seq)
        self.pending_leaderboard_seqs = {
            pending_seq
            for pending_seq in self.pending_leaderboard_seqs
            if pending_seq > self.last_leaderboard_seq
        }

    def enqueue_commentary(self, event: RealtimeCommentaryEvent) -> None:
        if self.commentary_queue.full():
            try:
                self.commentary_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self.commentary_queue.put_nowait(event)
        except asyncio.QueueFull:
            logger.debug("Dropping commentary event for slow client on %s", self.match_identifier)

    def enqueue_chat(self, event: RealtimeChatEvent) -> None:
        if self.chat_queue.full():
            try:
                self.chat_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self.chat_queue.put_nowait(event)
        except asyncio.QueueFull:
            logger.debug("Dropping chat event for slow client on %s", self.match_identifier)


class ConnectionManager:
    def __init__(
        self,
        *,
        queue_size: int | None = None,
        ball_cache_size: int = 128,
    ) -> None:
        self.queue_size = (
            settings.websocket_outbound_queue_size if queue_size is None else queue_size
        )
        self.ball_cache_size = ball_cache_size
        self._connections: dict[str, set[WebSocketClient]] = {}
        self._recent_balls: dict[str, dict[int, RealtimeBallEvent]] = {}
        self._lock = asyncio.Lock()

    async def register(
        self,
        websocket: WebSocket,
        *,
        match_identifier: str,
        match_id: UUID,
        since: int,
    ) -> WebSocketClient:
        client = WebSocketClient(
            websocket=websocket,
            match_identifier=match_identifier,
            match_id=match_id,
            last_seq=since,
            queue=asyncio.Queue(maxsize=self.queue_size),
            leaderboard_queue=asyncio.Queue(maxsize=self.queue_size),
            commentary_queue=asyncio.Queue(maxsize=self.queue_size),
            chat_queue=asyncio.Queue(maxsize=self.queue_size),
        )
        async with self._lock:
            self._connections.setdefault(match_identifier, set()).add(client)
        return client

    async def unregister(self, client: WebSocketClient) -> None:
        async with self._lock:
            clients = self._connections.get(client.match_identifier)
            if clients is None:
                return
            clients.discard(client)
            if not clients:
                self._connections.pop(client.match_identifier, None)
        client.disconnected.set()

    async def publish_sequence(self, match_identifier: str, seq: int) -> None:
        async with self._lock:
            clients = tuple(self._connections.get(match_identifier, ()))
        for client in clients:
            client.enqueue(seq)

    async def publish_ball_event(self, event: RealtimeBallEvent) -> None:
        async with self._lock:
            cache = self._recent_balls.setdefault(event.match_id, {})
            cache[event.seq] = event
            if len(cache) > self.ball_cache_size:
                oldest_seq = min(cache)
                cache.pop(oldest_seq, None)
            clients = tuple(self._connections.get(event.match_id, ()))
        for client in clients:
            client.enqueue(event.seq)

    async def get_cached_ball_events(
        self,
        match_identifier: str,
        *,
        after_seq: int,
        through_seq: int,
    ) -> list[RealtimeBallEvent] | None:
        if through_seq <= after_seq:
            return []
        async with self._lock:
            cache = self._recent_balls.get(match_identifier)
            if not cache:
                return None
            events: list[RealtimeBallEvent] = []
            for seq in range(after_seq + 1, through_seq + 1):
                event = cache.get(seq)
                if event is None:
                    return None
                events.append(event)
            return events

    async def publish_leaderboard(
        self,
        event: RealtimeLeaderboardEvent,
    ) -> None:
        async with self._lock:
            clients = tuple(self._connections.get(event.match_id, ()))
        for client in clients:
            client.enqueue_leaderboard(event)

    async def publish_commentary(
        self,
        event: RealtimeCommentaryEvent,
    ) -> None:
        async with self._lock:
            clients = tuple(self._connections.get(event.match_id, ()))
        for client in clients:
            client.enqueue_commentary(event)

    async def publish_chat(
        self,
        match_identifier: str,
        event: RealtimeChatEvent,
    ) -> None:
        async with self._lock:
            clients = tuple(self._connections.get(match_identifier, ()))
        for client in clients:
            client.enqueue_chat(event)

    async def activate_live(self, client: WebSocketClient) -> list[int]:
        async with self._lock:
            buffered: set[int] = set()
            while not client.queue.empty():
                seq = client.queue.get_nowait()
                if seq > client.last_seq:
                    buffered.add(seq)
            client.pending = buffered
            client.replaying = False
            return sorted(buffered)

    async def active_matches(self) -> dict[UUID, str]:
        async with self._lock:
            return {
                client.match_id: identifier
                for identifier, clients in self._connections.items()
                for client in clients
            }

    async def run_database_catchup(
        self,
        stop_event: asyncio.Event,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        interval_seconds: float | None = None,
    ) -> None:
        interval = (
            settings.websocket_catchup_seconds
            if interval_seconds is None
            else interval_seconds
        )
        while not stop_event.is_set():
            try:
                matches = await self.active_matches()
                if matches:
                    async with session_factory() as session:
                        rows = await session.execute(
                            select(Ball.match_id, func.max(Ball.seq))
                            .where(Ball.match_id.in_(matches))
                            .group_by(Ball.match_id)
                        )
                        high_water_marks = rows.all()
                        leaderboard_rows = await session.execute(
                            select(LeaderboardOutbox.payload)
                            .where(
                                LeaderboardOutbox.match_id.in_(matches),
                            )
                            .distinct(LeaderboardOutbox.match_id)
                            .order_by(
                                LeaderboardOutbox.match_id,
                                LeaderboardOutbox.created_at.desc(),
                                LeaderboardOutbox.id.desc(),
                            )
                        )
                        latest_leaderboards = leaderboard_rows.scalars().all()
                    for match_id, seq in high_water_marks:
                        await self.publish_sequence(matches[match_id], int(seq))
                    for payload in latest_leaderboards:
                        await self.publish_leaderboard(
                            RealtimeLeaderboardEvent.model_validate(payload)
                        )
            except Exception:
                logger.exception("WebSocket database catch-up failed; retrying")
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            except TimeoutError:
                pass
