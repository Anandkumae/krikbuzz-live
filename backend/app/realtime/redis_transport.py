import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any, Protocol

from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.ball_outbox import BallOutbox
from app.models.leaderboard_outbox import LeaderboardOutbox
from app.realtime.manager import ConnectionManager
from app.schemas.realtime import (
    RealtimeBallEvent,
    RealtimeChatEvent,
    RealtimeCommentaryEvent,
    RealtimeLeaderboardEvent,
)
from app.simulator.lock import LeaderLock

logger = logging.getLogger(__name__)
MATCH_CHANNEL = "match:{match_identifier}:balls"
MATCH_CHANNEL_PATTERN = "match:*:balls"
LEADERBOARD_CHANNEL = "match:{match_identifier}:leaderboard"
LEADERBOARD_CHANNEL_PATTERN = "match:*:leaderboard"
COMMENTARY_CHANNEL = "match:{match_identifier}:commentary"
COMMENTARY_CHANNEL_PATTERN = "match:*:commentary"
CHAT_CHANNEL = "match:{match_identifier}:chat"
CHAT_CHANNEL_PATTERN = "match:*:chat"
OUTBOX_LOCK_KEY = "krikbuzz:ball-outbox:leader"
LEADERBOARD_OUTBOX_LOCK_KEY = "krikbuzz:leaderboard-outbox:leader"


class PubSub(Protocol):
    async def psubscribe(self, *patterns: str) -> object: ...

    def listen(self) -> AsyncIterator[dict[str, Any]]: ...

    async def aclose(self) -> None: ...


class RedisSubscriptionClient(Protocol):
    def pubsub(self) -> PubSub: ...


class EventPublisher(Protocol):
    async def publish(self, channel: str, message: str) -> object: ...


class RedisEventSubscriber:
    def __init__(
        self,
        redis: RedisSubscriptionClient,
        manager: ConnectionManager,
        *,
        reconnect_seconds: float = 0.25,
        on_wicket: Any | None = None,
    ) -> None:
        self.redis = redis
        self.manager = manager
        self.reconnect_seconds = reconnect_seconds
        self.on_wicket = on_wicket
        self._background_tasks: set[asyncio.Task[Any]] = set()

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            pubsub: PubSub | None = None
            try:
                pubsub = self.redis.pubsub()
                await pubsub.psubscribe(
                    MATCH_CHANNEL_PATTERN,
                    LEADERBOARD_CHANNEL_PATTERN,
                    COMMENTARY_CHANNEL_PATTERN,
                    CHAT_CHANNEL_PATTERN,
                )
                async for message in pubsub.listen():
                    if stop_event.is_set():
                        return
                    if message.get("type") != "pmessage":
                        continue
                    try:
                        event_data = message["data"]
                        if isinstance(event_data, bytes):
                            event_data = event_data.decode("utf-8")
                        event_payload = json.loads(event_data)
                        if not isinstance(event_payload, dict):
                            raise ValueError("match event payload must be an object")
                        event_type = event_payload.get("type")
                        if event_type == "ball":
                            event = RealtimeBallEvent.model_validate_json(event_data)
                            await self.manager.publish_ball_event(event)
                            if event.wicket and self.on_wicket is not None:
                                task = asyncio.create_task(self.on_wicket(event))
                                self._background_tasks.add(task)
                                task.add_done_callback(self._background_tasks.discard)
                        elif event_type == "leaderboard":
                            event = RealtimeLeaderboardEvent.model_validate_json(
                                event_data
                            )
                            await self.manager.publish_leaderboard(event)
                        elif event_type == "commentary":
                            event = RealtimeCommentaryEvent.model_validate_json(
                                event_data
                            )
                            await self.manager.publish_commentary(event)
                        elif event_type == "chat":
                            channel = message.get("channel", "")
                            if isinstance(channel, bytes):
                                channel = channel.decode("utf-8")
                            parts = str(channel).split(":")
                            if len(parts) != 3 or parts[0] != "match" or parts[2] != "chat":
                                raise ValueError(
                                    f"Invalid chat event channel: {channel!r}"
                                )
                            match_identifier = parts[1]
                            event = RealtimeChatEvent.model_validate_json(
                                event_data
                            )
                            await self.manager.publish_chat(
                                match_identifier,
                                event,
                            )
                        else:
                            logger.warning(
                                "Ignoring unsupported Redis match event type %r",
                                event_type,
                            )
                    except (KeyError, TypeError, UnicodeDecodeError, ValueError):
                        logger.exception("Ignoring malformed Redis match event")
                        continue
            except RedisError:
                logger.exception("Redis Pub/Sub disconnected; reconnecting")
            finally:
                if pubsub is not None:
                    try:
                        await pubsub.aclose()
                    except RedisError:
                        logger.exception("Could not close the Redis Pub/Sub connection")
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=self.reconnect_seconds,
                )
            except TimeoutError:
                pass


class _OutboxRelay:
    def __init__(
        self,
        publisher: EventPublisher,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        lock: LeaderLock,
        poll_seconds: float | None = None,
    ) -> None:
        self.publisher = publisher
        self.lock = lock
        self.session_factory = session_factory
        self.poll_seconds = (
            settings.outbox_poll_interval_seconds
            if poll_seconds is None
            else poll_seconds
        )

    async def publish_one(self) -> bool:
        raise NotImplementedError

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        lock = self.lock
        while not stop_event.is_set():
            leader_stop = asyncio.Event()
            renewal_task: asyncio.Task[None] | None = None
            lost_event = asyncio.Event()
            acquired = False
            try:
                acquired = await lock.acquire()
                if not acquired:
                    await self._wait(stop_event, self.poll_seconds)
                    continue
                renewal_task = asyncio.create_task(
                    lock.renew_until_stopped(leader_stop, lost_event)
                )
                while not stop_event.is_set() and not lost_event.is_set():
                    try:
                        has_published = await self.publish_one()
                    except (RedisError, OSError):
                        logger.exception("Outbox publish failed; event remains pending")
                        break
                    except Exception:
                        logger.exception("Outbox dispatch failed; retrying")
                        break
                    if not has_published:
                        await self._wait(stop_event, self.poll_seconds)
            except RedisError:
                logger.exception("Could not acquire the outbox leader lock")
            finally:
                leader_stop.set()
                if renewal_task is not None:
                    renewal_task.cancel()
                    try:
                        await renewal_task
                    except asyncio.CancelledError:
                        pass
                if acquired:
                    await lock.release()
            if not stop_event.is_set():
                await self._wait(stop_event, self.poll_seconds)

    @staticmethod
    async def _wait(stop_event: asyncio.Event, timeout: float) -> None:
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=timeout)
        except TimeoutError:
            pass


class BallOutboxRelay(_OutboxRelay):
    async def publish_one(self) -> bool:
        async with self.session_factory() as session:
            async with session.begin():
                outbox_event = await session.scalar(
                    select(BallOutbox)
                    .where(BallOutbox.published_at.is_(None))
                    .order_by(BallOutbox.match_id, BallOutbox.seq)
                    .limit(1)
                    .with_for_update()
                )
                if outbox_event is None:
                    return False
                event = RealtimeBallEvent.model_validate(outbox_event.payload)
                channel = MATCH_CHANNEL.format(
                    match_identifier=event.match_id
                )
                await self.publisher.publish(
                    channel,
                    event.model_dump_json(by_alias=True),
                )
                outbox_event.published_at = datetime.now(timezone.utc)
        return True


class LeaderboardOutboxRelay(_OutboxRelay):
    async def publish_one(self) -> bool:
        async with self.session_factory() as session:
            async with session.begin():
                outbox_event = await session.scalar(
                    select(LeaderboardOutbox)
                    .where(LeaderboardOutbox.published_at.is_(None))
                    .order_by(
                        LeaderboardOutbox.match_id,
                        LeaderboardOutbox.created_at,
                        LeaderboardOutbox.id,
                    )
                    .limit(1)
                    .with_for_update()
                )
                if outbox_event is None:
                    return False
                event = RealtimeLeaderboardEvent.model_validate(
                    outbox_event.payload
                )
                channel = LEADERBOARD_CHANNEL.format(
                    match_identifier=event.match_id
                )
                await self.publisher.publish(
                    channel,
                    event.model_dump_json(by_alias=True),
                )
                outbox_event.published_at = datetime.now(timezone.utc)
        return True
