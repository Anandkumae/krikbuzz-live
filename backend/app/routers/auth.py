from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.rate_limit import SlidingWindowRateLimiter, get_client_ip
from app.core.security import create_access_token
from app.dependencies.auth import get_current_user
from app.dependencies.database import get_db
from app.models.user import User
from app.schemas.user import AuthResponse, LoginRequest, UserCreate, UserRead
from app.services.auth import DuplicateEmailError, authenticate_user, signup_fan

router = APIRouter(prefix="/api/auth", tags=["authentication"])


def _cookie_params() -> tuple[Literal["lax", "strict", "none"], bool]:
    raw_samesite = settings.auth_cookie_samesite.strip().lower()
    samesite_value: Literal["lax", "strict", "none"] = (
        raw_samesite  # type: ignore[assignment]
        if raw_samesite in ("lax", "strict", "none")
        else "lax"
    )
    # Browsers require Secure=True whenever SameSite=None
    secure = settings.auth_cookie_secure or samesite_value == "none"
    return samesite_value, secure


def _set_auth_cookie(response: Response, token: str) -> None:
    samesite_value, secure = _cookie_params()
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=token,
        max_age=settings.access_token_expire_minutes * 60,
        httponly=True,
        secure=secure,
        samesite=samesite_value,
        path="/",
    )


def _get_limiter(request: Request, name: str, max_requests: int) -> SlidingWindowRateLimiter:
    limiter = getattr(request.app.state, name, None)
    if limiter is None:
        limiter = SlidingWindowRateLimiter(
            getattr(request.app.state, "redis", None),
            namespace=name,
            max_requests=max_requests,
            window_seconds=60,
        )
        setattr(request.app.state, name, limiter)
    return limiter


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
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db),
) -> AuthResponse:
    if settings.endpoint_rate_limit_enabled:
        limiter = _get_limiter(request, "signup_rate_limiter", max_requests=5)
        if not await limiter.allow(get_client_ip(request)):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many signup attempts. Please try again shortly.",
                headers={"Retry-After": "60"},
            )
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
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db),
) -> AuthResponse:
    if settings.endpoint_rate_limit_enabled:
        limiter = _get_limiter(request, "login_rate_limiter", max_requests=10)
        if not await limiter.allow(get_client_ip(request)):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts. Please wait a minute and retry.",
                headers={"Retry-After": "60"},
            )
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
    samesite_value, secure = _cookie_params()
    response.delete_cookie(
        key=settings.auth_cookie_name,
        path="/",
        httponly=True,
        secure=secure,
        samesite=samesite_value,
    )
    return {"status": "logged_out"}


@router.get("/me", response_model=UserRead)
async def me(current_user: User = Depends(get_current_user)) -> UserRead:
    return UserRead.model_validate(current_user)
