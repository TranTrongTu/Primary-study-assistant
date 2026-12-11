from datetime import datetime

from pydantic import EmailStr
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from backend.src.core.security import hash_password_async, verify_password_async
from backend.src.exceptions.core import (
    ExceptionAuthentication_401,
    ExceptionTakenInfo_409,
)
from backend.src.models_schema.user.user import (
    User,
    UserInput,
    UserPasswordChange,
    UserUpdate,
)

# ----- CREATE ----- #


async def check_email_exists(session: AsyncSession, email: EmailStr):
    query = select(User).where(func.lower(User.email) == email.strip().lower())
    user = (await session.execute(query)).scalars().first()

    if user is not None:
        raise ExceptionTakenInfo_409("user", "email")


async def commit_unique_email(session: AsyncSession) -> None:
    """Commit, turning a lost race on the unique email index into the same 409."""
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        if "uq_user_email_lower" in str(error.orig):
            raise ExceptionTakenInfo_409("user", "email") from error
        raise


async def register_user(
    session: AsyncSession, current_datetime: datetime, user_input: UserInput
) -> User:
    await check_email_exists(session, user_input.email)
    await session.commit()

    hashed_password = await hash_password_async(user_input.password)
    user = User.model_validate(
        user_input.model_dump(),
        update={
            "hashed_password": hashed_password,
            "created_at": current_datetime,
        },
    )

    session.add(user)
    await commit_unique_email(session)

    return user


# ----- READ ----- #


async def read_user(user: User) -> User:
    return user


# ----- UPDATE ----- #


async def update_user(
    user: User, session: AsyncSession, user_update: UserUpdate
) -> User:
    update_contents = user_update.model_dump(exclude_unset=True)

    new_email = update_contents.get("email", None)
    if new_email and new_email.lower() != user.email.lower():
        await check_email_exists(session, new_email)

    user.sqlmodel_update(update_contents)

    await commit_unique_email(session)
    return user


async def update_password(
    user: User, session: AsyncSession, password_change: UserPasswordChange
) -> None:
    if not await verify_password_async(
        password_change.old_password, user.hashed_password
    ):
        raise ExceptionAuthentication_401()

    update = {
        "hashed_password": await hash_password_async(password_change.new_password),
        "token_version": user.token_version + 1,
    }
    user.sqlmodel_update(update)

    await session.commit()
