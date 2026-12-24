from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password, verify_password
from app.models.user import User
from app.repositories.users import create_fan_user, get_user_by_email
from app.schemas.user import LoginRequest, UserCreate


class DuplicateEmailError(Exception):
    pass


async def signup_fan(session: AsyncSession, payload: UserCreate) -> User:
    user = await create_fan_user(
        session,
        email=str(payload.email).casefold(),
        password_hash=hash_password(payload.password),
        name=payload.name,
    )
    if user is None:
        raise DuplicateEmailError
    return user


async def authenticate_user(
    session: AsyncSession,
    payload: LoginRequest,
) -> User | None:
    user = await get_user_by_email(session, str(payload.email).casefold())
    if user is None or not verify_password(payload.password, user.password_hash):
        return None
    return user
