import asyncio
from datetime import datetime, timedelta

import jwt
from pwdlib import PasswordHash

from backend.src.core.config import settings

password_hasher = PasswordHash.recommended()

DUMMY_PASSWORD_HASH = "$argon2id$v=19$m=65536,t=3,p=4$G2cBxzF8vfN1DcBl8MKqhA$MeuvTNFv+5KpsyY6cxegwP1P2UbrWLq6Xyaq/S+h8v0"


# Argon2 is slow on purpose and uses 64 MB per call: run it off the event loop, but
# only a couple at a time so that a burst of logins cannot run out of memory
_hashing_slots = asyncio.Semaphore(2)


async def hash_password_async(password: str) -> str:
    async with _hashing_slots:
        return await asyncio.to_thread(get_hashed_password, password)


async def verify_password_async(password: str, hashed_password: str) -> bool:
    async with _hashing_slots:
        return await asyncio.to_thread(verify_password, password, hashed_password)


def get_hashed_password(password: str):
    return password_hasher.hash(password)


def verify_password(password: str, hashed_password: str):
    return password_hasher.verify(password, hashed_password)


def create_token(data: dict, current_datetime: datetime) -> str:
    data = data.copy()

    data.update(
        {
            "iat": current_datetime,
            "exp": current_datetime + timedelta(hours=settings.TOKEN_EXPIRY_HOURS),
        }
    )

    token = jwt.encode(
        payload=data,
        key=settings.PRIVATE_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )

    return token
