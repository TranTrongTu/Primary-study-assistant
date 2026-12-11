from datetime import datetime

from pydantic import EmailStr
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func
from sqlmodel import select

from backend.src.core.security import (
    DUMMY_PASSWORD_HASH,
    create_token,
    verify_password_async,
)
from backend.src.exceptions.core import ExceptionAuthentication_401
from backend.src.models_schema.auth.auth import Token
from backend.src.models_schema.user.user import User


async def authenticate_user(
    session: AsyncSession, email: EmailStr, password: str
) -> User:
    # Case is ignored, like the unique index on email: at most one account matches
    query = select(User).where(func.lower(User.email) == email.strip().lower())
    user = (await session.execute(query)).scalars().first()

    await session.close()

    if user is None:
        # Mimics password check delay
        await verify_password_async("WRONG PASSWORD", DUMMY_PASSWORD_HASH)
        raise ExceptionAuthentication_401()

    if not await verify_password_async(password, user.hashed_password):
        raise ExceptionAuthentication_401()

    return user


async def login_for_token(
    session: AsyncSession,
    current_datetime: datetime,
    email: EmailStr,
    password: str,
) -> Token:
    user = await authenticate_user(session, email, password)

    await session.close()

    data = {"sub": str(user.id), "ver": user.token_version}

    token_str = create_token(data, current_datetime)

    return Token(access_token=token_str, token_type="bearer")
