from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import engine


@pytest.fixture(autouse=True)
def disable_live_ai_in_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent automated tests from calling the live paid Gemini API."""
    monkeypatch.setattr(settings, "ai_commentary_worker_enabled", False)
    monkeypatch.setattr(settings, "gemini_api_key", None)
    monkeypatch.setattr(settings, "simulator_auto_start", False)
    monkeypatch.setattr(settings, "cricket_api_key", None)
    monkeypatch.setattr(settings, "cricket_api_auto_poll", False)
    monkeypatch.setattr(settings, "endpoint_rate_limit_enabled", False)


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            session = AsyncSession(
                bind=connection,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                await session.close()
                await transaction.rollback()
    finally:
        await engine.dispose()
