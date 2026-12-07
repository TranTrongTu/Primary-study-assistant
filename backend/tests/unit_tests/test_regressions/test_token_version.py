"""Changing the password signs out every earlier login."""

from datetime import datetime, timezone

from httpx import AsyncClient

from backend.src.core.security import create_token
from backend.src.models_schema.user.user import User


async def test_an_old_token_stops_working(
    client: AsyncClient, register_user_test: User
):
    now = datetime.now(timezone.utc)
    current = register_user_test.token_version

    def headers(version: int):
        token = create_token({"sub": str(register_user_test.id), "ver": version}, now)
        return {"Authorization": f"Bearer {token}"}

    ok = await client.get("/api/user/me", headers=headers(current))
    stale = await client.get("/api/user/me", headers=headers(current - 1))

    assert ok.status_code == 200
    assert stale.status_code == 401
