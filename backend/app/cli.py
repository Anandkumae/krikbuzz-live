import argparse
import asyncio
import sys

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.user import User


async def promote_admin(email: str) -> bool:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            result = await session.execute(
                select(User)
                .where(User.email == email)
                .with_for_update()
            )
            user = result.scalar_one_or_none()
            if user is None:
                print(f"No account exists for {email}.", file=sys.stderr)
                return False
            if user.role == "admin":
                print(f"{email} is already an admin.")
                return True
            user.role = "admin"
    print(f"Promoted {email} to admin.")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Krikbuzz Live administrative account tools")
    subparsers = parser.add_subparsers(dest="command", required=True)
    promote_parser = subparsers.add_parser(
        "promote-admin",
        help="promote an existing account to admin",
    )
    promote_parser.add_argument("--email", required=True)
    arguments = parser.parse_args()

    try:
        email = str(TypeAdapter(EmailStr).validate_python(arguments.email)).casefold()
    except ValidationError as error:
        print(f"Invalid email: {error}", file=sys.stderr)
        return 2

    print(f"Promote existing account {email} to admin.")
    confirmation = input(f"Type {email} to confirm: ")
    if confirmation != email:
        print("Promotion cancelled; no changes made.", file=sys.stderr)
        return 1

    return 0 if asyncio.run(promote_admin(email)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
