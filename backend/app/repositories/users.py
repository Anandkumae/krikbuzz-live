from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    result = await session.execute(select(User).where(User.email == email))
    return result.scalar_one_or_none()


async def create_fan_user(
    session: AsyncSession,
    *,
    email: str,
    password_hash: str,
    name: str,
) -> User | None:
    statement = (
        insert(User)
        .values(
            email=email,
            password_hash=password_hash,
            name=name,
            role="fan",
        )
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User.id)
    )
    user_id = (await session.execute(statement)).scalar_one_or_none()
    if user_id is None:
        return None
    return await session.get(User, UUID(str(user_id)))
