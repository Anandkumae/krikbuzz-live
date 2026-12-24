from collections.abc import Awaitable, Callable
from typing import Literal
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decode_access_token
from app.dependencies.database import get_db
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


def unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_db),
) -> User:
    token: str | None = None
    if credentials is not None and credentials.scheme.lower() == "bearer":
        token = credentials.credentials
    else:
        cookie_token = request.cookies.get(settings.auth_cookie_name)
        if cookie_token:
            token = cookie_token

    if not token:
        raise unauthorized()

    try:
        claims = decode_access_token(token)
        subject = claims.get("sub")
        token_role = claims.get("role")
        if not isinstance(subject, str) or token_role not in ("fan", "admin"):
            raise unauthorized()
        user_id = UUID(subject)
    except (jwt.InvalidTokenError, TypeError, ValueError):
        raise unauthorized() from None

    user = await session.get(User, user_id)
    if user is None or user.role != token_role:
        raise unauthorized()
    return user


def require_role(
    role: Literal["fan", "admin"],
) -> Callable[..., Awaitable[User]]:
    async def role_dependency(
        current_user: User = Depends(get_current_user),
    ) -> User:
        if current_user.role != role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return current_user

    return role_dependency
