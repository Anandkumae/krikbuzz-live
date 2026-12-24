import asyncio
import json
import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from websockets.asyncio.client import ClientConnection, connect

from app.core.database import AsyncSessionLocal
from app.main import app
from app.repositories.realtime import match_high_water_mark
from app.services.matches import get_match_by_identifier
from app.simulator.engine import Simulator


@asynccontextmanager
async def running_api() -> AsyncGenerator[str, None]:
    async with app.router.lifespan_context(app):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.setblocking(False)
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                lifespan="off",
                log_level="error",
                access_log=False,
                ws_ping_interval=None,
            )
        )
        server_task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            for _ in range(500):
                if server.started:
                    break
                if server_task.done():
                    await server_task
                await asyncio.sleep(0.01)
            else:
                raise TimeoutError("Uvicorn did not become ready")
            yield f"ws://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)
            listener.close()


async def current_high_water_mark(match_identifier: str = "demo") -> int:
    async with AsyncSessionLocal() as session:
        match = await get_match_by_identifier(session, match_identifier)
        assert match is not None
        return await match_high_water_mark(session, match.id)


async def open_ready_socket(
    base_url: str,
    *,
    match_identifier: str = "demo",
    since: int = 0,
) -> ClientConnection:
    websocket = await connect(
        f"{base_url}/ws?matchId={match_identifier}&since={since}",
        open_timeout=10,
        close_timeout=1,
        max_size=1_048_576,
    )
    while True:
        message = json.loads(await websocket.recv())
        if message.get("type") == "ready":
            return websocket
        if message.get("type") == "ping":
            await websocket.send(json.dumps({"type": "pong"}))


async def receive_ball(websocket: ClientConnection) -> dict[str, Any]:
    while True:
        message = json.loads(await websocket.recv())
        if message.get("type") == "ping":
            await websocket.send(json.dumps({"type": "pong"}))
        elif message.get("type") == "ball":
            return message


async def generate_ball(match_identifier: str = "demo") -> int:
    event = await Simulator(match_slug=match_identifier).tick_once()
    return event.seq
