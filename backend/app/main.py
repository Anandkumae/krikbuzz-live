from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI

from app.core.database import engine, validate_database_connection
from app.routers.auth import router as auth_router
from app.schemas.health import HealthResponse


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    await validate_database_connection()
    yield
    await engine.dispose()


app = FastAPI(
    title="Krikbuzz Live API",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(auth_router)


@app.get("/api/health")
async def health() -> HealthResponse:
    return {"status": "ok"}
