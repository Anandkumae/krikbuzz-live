import asyncio
import json
import logging
import time

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.realtime.manager import ConnectionManager, WebSocketClient
from app.repositories.realtime import match_high_water_mark, replay_match_events
from app.services.matches import get_match_by_identifier

logger = logging.getLogger(__name__)
router = APIRouter(tags=["realtime"])


async def _receive_control_messages(
    websocket: WebSocket,
    client: WebSocketClient,
) -> None:
    try:
        while True:
            message = json.loads(await websocket.receive_text())
            if not isinstance(message, dict) or message.get("type") != "pong":
                client.invalid_message.set()
                return
            client.last_pong_monotonic = time.monotonic()
    except WebSocketDisconnect:
        client.disconnected.set()
    except json.JSONDecodeError:
        client.invalid_message.set()


async def _send_events_through(
    websocket: WebSocket,
    client: WebSocketClient,
    through_seq: int,
    *,
    manager: ConnectionManager | None = None,
) -> bool:
    events = (
        await manager.get_cached_ball_events(
            client.match_identifier,
            after_seq=client.last_seq,
            through_seq=through_seq,
        )
        if manager is not None
        else None
    )
    if events is None:
        async with AsyncSessionLocal() as session:
            events = await replay_match_events(
                session,
                match_id=client.match_id,
                match_identifier=client.match_identifier,
                after_seq=client.last_seq,
                through_seq=through_seq,
            )
    for event in events:
        if client.overflowed.is_set():
            return False
        if event.seq != client.last_seq + 1:
            logger.error(
                "Durable ball sequence gap for match %s: expected %s, got %s",
                client.match_identifier,
                client.last_seq + 1,
                event.seq,
            )
            return False
        await websocket.send_json(event.model_dump(mode="json", by_alias=True))
        client.mark_delivered(event.seq)
    return client.last_seq >= through_seq


async def _close(
    websocket: WebSocket,
    *,
    code: int,
    reason: str,
) -> None:
    try:
        await websocket.close(code=code, reason=reason)
    except (RuntimeError, WebSocketDisconnect):
        logger.debug("WebSocket was already disconnected during close")


@router.websocket("/ws")
async def match_websocket(
    websocket: WebSocket,
    matchId: str = Query(min_length=1),
    since: int = Query(default=0, ge=0),
) -> None:
    origin = websocket.headers.get("origin")
    if origin is not None and origin not in settings.cors_origin_list:
        logger.warning("Rejected WebSocket connection from disallowed origin: %r", origin)
        await websocket.close(code=1008, reason="Origin not allowed")
        return

    async with AsyncSessionLocal() as session:
        match = await get_match_by_identifier(session, matchId)
    if match is None:
        await websocket.close(code=1008, reason="Unknown match")
        return

    match_identifier = match.slug or str(match.id)
    match_id = match.id
    await websocket.accept()
    manager: ConnectionManager = websocket.app.state.connection_manager
    client = await manager.register(
        websocket,
        match_identifier=match_identifier,
        match_id=match_id,
        since=since,
    )
    receiver_task: asyncio.Task[None] | None = None
    try:
        async with AsyncSessionLocal() as session:
            high_water_mark = await match_high_water_mark(session, match_id)
        client.set_high_water_mark(high_water_mark)
        if since > high_water_mark:
            await _close(
                websocket,
                code=1008,
                reason="since is ahead of the current match sequence",
            )
            return
        if not await _send_events_through(websocket, client, high_water_mark):
            if client.overflowed.is_set():
                await _close(
                    websocket,
                    code=1013,
                    reason="Replay buffer overflow; reconnect from last seq",
                )
            else:
                await _close(
                    websocket,
                    code=1011,
                    reason="Could not replay a contiguous ball sequence",
                )
            return
        buffered_sequences = await manager.activate_live(client)
        if buffered_sequences and not await _send_events_through(
            websocket,
            client,
            buffered_sequences[-1],
        ):
            if client.overflowed.is_set():
                await _close(
                    websocket,
                    code=1013,
                    reason="Replay buffer overflow; reconnect from last seq",
                )
            else:
                await _close(
                    websocket,
                    code=1011,
                    reason="Could not flush a contiguous ball sequence",
                )
            return
        if client.overflowed.is_set():
            await _close(
                websocket,
                code=1013,
                reason="Replay buffer overflow; reconnect from last seq",
            )
            return
        await websocket.send_json({"type": "ready", "seq": client.last_seq})
        receiver_task = asyncio.create_task(
            _receive_control_messages(websocket, client)
        )
        heartbeat_seconds = settings.websocket_heartbeat_seconds
        last_ping: float | None = None

        while True:
            signal_task = asyncio.create_task(client.queue.get())
            disconnected_task = asyncio.create_task(client.disconnected.wait())
            overflow_task = asyncio.create_task(client.overflowed.wait())
            invalid_message_task = asyncio.create_task(
                client.invalid_message.wait()
            )
            leaderboard_task = asyncio.create_task(
                client.leaderboard_queue.get()
            )
            commentary_task = asyncio.create_task(
                client.commentary_queue.get()
            )
            chat_task = asyncio.create_task(
                client.chat_queue.get()
            )
            done, pending = await asyncio.wait(
                {
                    signal_task,
                    disconnected_task,
                    overflow_task,
                    invalid_message_task,
                    leaderboard_task,
                    commentary_task,
                    chat_task,
                },
                timeout=heartbeat_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if disconnected_task in done:
                return
            if overflow_task in done:
                await _close(
                    websocket,
                    code=1013,
                    reason="Outbound buffer overflow; reconnect from last seq",
                )
                return
            if invalid_message_task in done:
                await _close(websocket, code=1003, reason="Expected a pong message")
                return
            if leaderboard_task in done:
                event = leaderboard_task.result()
                if event.seq > client.last_leaderboard_seq:
                    await websocket.send_json(
                        event.model_dump(mode="json", by_alias=True)
                    )
                    client.mark_leaderboard_delivered(event.seq)
                else:
                    client.pending_leaderboard_seqs.discard(event.seq)
            if commentary_task in done:
                commentary_event = commentary_task.result()
                await websocket.send_json(
                    commentary_event.model_dump(mode="json", by_alias=True)
                )
            if chat_task in done:
                chat_event = chat_task.result()
                await websocket.send_json(
                    chat_event.model_dump(mode="json", by_alias=True)
                )
            if signal_task not in done:
                now = time.monotonic()
                if (
                    last_ping is not None
                    and now - client.last_pong_monotonic >= heartbeat_seconds * 2
                ):
                    await _close(websocket, code=1001, reason="Heartbeat timed out")
                    return
                if (
                    leaderboard_task in done
                    or commentary_task in done
                    or chat_task in done
                ):
                    continue
                await websocket.send_json(
                    {"type": "ping", "timestamp": now}
                )
                last_ping = now
                continue
            through_seq = signal_task.result()
            if through_seq <= client.last_seq:
                client.pending.discard(through_seq)
                continue
            if not await _send_events_through(
                websocket,
                client,
                through_seq,
                manager=manager,
            ):
                if client.overflowed.is_set():
                    await _close(
                        websocket,
                        code=1013,
                        reason="Outbound buffer overflow; reconnect from last seq",
                    )
                else:
                    await _close(
                        websocket,
                        code=1011,
                        reason="Could not replay a contiguous ball sequence",
                    )
                return
    except WebSocketDisconnect:
        client.disconnected.set()
    finally:
        if receiver_task is not None:
            receiver_task.cancel()
            await asyncio.gather(receiver_task, return_exceptions=True)
        await manager.unregister(client)
