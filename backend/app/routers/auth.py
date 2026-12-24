from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.dependencies.database import get_db
from app.models.user import User
from app.schemas.user import AuthResponse, LoginRequest, UserCreate, UserRead
from app.services.auth import DuplicateEmailError, authenticate_user, signup_fan

router = APIRouter(prefix="/api/auth", tags=["authentication"])


def auth_response(user: User) -> AuthResponse:
    return AuthResponse(
        token=create_access_token(user),
        user=UserRead.model_validate(user),
    )


@router.post("/signup", response_model=AuthResponse)
async def signup(
    payload: UserCreate,
    session: AsyncSession = Depends(get_db),
) -> AuthResponse:
    try:
        user = await signup_fan(session, payload)
    except DuplicateEmailError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from None
    return auth_response(user)


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db),
) -> AuthResponse:
    user = await authenticate_user(session, payload)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return auth_response(user)
