from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.dependencies.auth import get_current_user
from app.dependencies.database import get_db
from app.models.user import User
from app.schemas.user import AuthResponse, LoginRequest, UserCreate, UserRead
from app.services.auth import DuplicateEmailError, authenticate_user, signup_fan

router = APIRouter(prefix="/api/auth", tags=["authentication"])


def _set_auth_cookie(response: Response, token: str) -> None:
    samesite_value: Literal["lax", "strict", "none"] = (
        settings.auth_cookie_samesite.lower()  # type: ignore[assignment]
        if settings.auth_cookie_samesite.lower() in ("lax", "strict", "none")
        else "lax"
    )
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=token,
        max_age=settings.access_token_expire_minutes * 60,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite=samesite_value,
        path="/",
    )


def auth_response(user: User, response: Response) -> AuthResponse:
    token = create_access_token(user)
    _set_auth_cookie(response, token)
    return AuthResponse(
        token=token,
        user=UserRead.model_validate(user),
    )


@router.post("/signup", response_model=AuthResponse)
async def signup(
    payload: UserCreate,
    response: Response,
    session: AsyncSession = Depends(get_db),
) -> AuthResponse:
    try:
        user = await signup_fan(session, payload)
    except DuplicateEmailError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from None
    return auth_response(user, response)


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_db),
) -> AuthResponse:
    user = await authenticate_user(session, payload)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return auth_response(user, response)


@router.post("/logout")
async def logout(response: Response) -> dict[str, str]:
    response.delete_cookie(
        key=settings.auth_cookie_name,
        path="/",
        httponly=True,
        secure=settings.auth_cookie_secure,
    )
    return {"status": "logged_out"}


@router.get("/me", response_model=UserRead)
async def me(current_user: User = Depends(get_current_user)) -> UserRead:
    return UserRead.model_validate(current_user)
