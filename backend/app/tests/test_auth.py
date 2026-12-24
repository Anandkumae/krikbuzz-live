from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.dependencies.auth import require_role
from app.dependencies.database import get_db
from app.models.user import User
from app.routers.auth import router as auth_router

auth_test_app = FastAPI()
auth_test_app.include_router(auth_router)


@auth_test_app.get("/test/protected/fan")
async def protected_fan(user: User = Depends(require_role("fan"))) -> dict[str, str]:
    return {"role": user.role}


@auth_test_app.get("/test/protected/admin")
async def protected_admin(user: User = Depends(require_role("admin"))) -> dict[str, str]:
    return {"role": user.role}


@pytest.fixture
async def auth_client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    async def override_get_db():
        yield db_session

    auth_test_app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=auth_test_app),
            base_url="http://test",
        ) as client:
            yield client
    finally:
        auth_test_app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_signup_creates_fan_and_returns_signed_token(auth_client: AsyncClient) -> None:
    response = await auth_client.post(
        "/api/auth/signup",
        json={
            "email": "fan@example.com",
            "password": "securePassword123",
            "name": "Anand",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"token", "user"}
    assert payload["user"]["email"] == "fan@example.com"
    assert payload["user"]["name"] == "Anand"
    assert payload["user"]["role"] == "fan"
    assert set(payload["user"]) == {"id", "email", "name", "role"}
    claims = decode_access_token(payload["token"])
    assert claims["sub"] == payload["user"]["id"]
    assert claims["role"] == "fan"
    assert payload["token"].count(".") == 2


@pytest.mark.asyncio
async def test_duplicate_signup_is_rejected(auth_client: AsyncClient) -> None:
    request = {
        "email": "duplicate@example.com",
        "password": "securePassword123",
        "name": "Fan",
    }

    first = await auth_client.post("/api/auth/signup", json=request)
    second_request = {**request, "email": request["email"].upper()}
    second = await auth_client.post("/api/auth/signup", json=second_request)

    assert first.status_code == 200
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_login_succeeds_and_wrong_password_fails(auth_client: AsyncClient) -> None:
    await auth_client.post(
        "/api/auth/signup",
        json={
            "email": "login@example.com",
            "password": "securePassword123",
            "name": "Fan",
        },
    )

    success = await auth_client.post(
        "/api/auth/login",
        json={"email": "login@example.com", "password": "securePassword123"},
    )
    failure = await auth_client.post(
        "/api/auth/login",
        json={"email": "login@example.com", "password": "incorrectPassword"},
    )

    assert success.status_code == 200
    assert set(success.json()) == {"token", "user"}
    assert set(success.json()["user"]) == {"id", "email", "name", "role"}
    assert success.json()["user"]["role"] == "fan"
    assert failure.status_code == 401


@pytest.mark.asyncio
async def test_signup_rejects_admin_role_and_invalid_password(
    auth_client: AsyncClient,
) -> None:
    admin_attempt = await auth_client.post(
        "/api/auth/signup",
        json={
            "email": "admin-attempt@example.com",
            "password": "securePassword123",
            "name": "Not Admin",
            "role": "admin",
        },
    )
    short_password = await auth_client.post(
        "/api/auth/signup",
        json={"email": "short@example.com", "password": "short", "name": "Fan"},
    )
    invalid_email = await auth_client.post(
        "/api/auth/signup",
        json={"email": "not-an-email", "password": "securePassword123", "name": "Fan"},
    )

    assert admin_attempt.status_code == 422
    assert short_password.status_code == 422
    assert invalid_email.status_code == 422


@pytest.mark.asyncio
async def test_fan_can_access_fan_route_but_not_admin_route(
    auth_client: AsyncClient,
) -> None:
    signup = await auth_client.post(
        "/api/auth/signup",
        json={
            "email": "fan-access@example.com",
            "password": "securePassword123",
            "name": "Fan",
        },
    )
    headers = {"Authorization": f"Bearer {signup.json()['token']}"}

    fan_response = await auth_client.get("/test/protected/fan", headers=headers)
    admin_response = await auth_client.get("/test/protected/admin", headers=headers)

    assert fan_response.status_code == 200
    assert fan_response.json() == {"role": "fan"}
    assert admin_response.status_code == 403


@pytest.mark.asyncio
async def test_admin_can_access_admin_route(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    admin = User(
        email="admin-access@example.com",
        password_hash=hash_password("securePassword123"),
        name="Admin",
        role="admin",
    )
    db_session.add(admin)
    await db_session.flush()
    token = create_access_token(admin)

    response = await auth_client.get(
        "/test/protected/admin",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json() == {"role": "admin"}


@pytest.mark.asyncio
async def test_missing_invalid_and_expired_tokens_are_unauthorized(
    auth_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    user = User(
        email="token-user@example.com",
        password_hash=hash_password("securePassword123"),
        name="Fan",
    )
    db_session.add(user)
    await db_session.flush()
    expired_token = create_access_token(
        user,
        expires_delta=timedelta(seconds=-1),
    )
    valid_token = create_access_token(user)
    token_parts = valid_token.split(".")
    token_parts[2] = ("A" if token_parts[2][0] != "A" else "B") + token_parts[2][1:]
    tampered_token = ".".join(token_parts)

    missing = await auth_client.get("/test/protected/fan")
    invalid = await auth_client.get(
        "/test/protected/fan",
        headers={"Authorization": "Bearer not-a-jwt"},
    )
    tampered = await auth_client.get(
        "/test/protected/fan",
        headers={"Authorization": f"Bearer {tampered_token}"},
    )
    expired = await auth_client.get(
        "/test/protected/fan",
        headers={"Authorization": f"Bearer {expired_token}"},
    )

    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert tampered.status_code == 401
    assert expired.status_code == 401


def test_passwords_are_hashed_with_argon2() -> None:
    password = "securePassword123"
    password_hash = hash_password(password)

    assert password_hash.startswith("$argon2")
    assert password_hash != password
    assert verify_password(password, password_hash)
    assert not verify_password("wrongPassword", password_hash)
