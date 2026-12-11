"""
What one account may store: one account per email (case ignored, enforced by the
database), and a cap on interactions and notes so one account cannot fill the database.
"""

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import func, select

from backend.src.core.config import settings
from backend.src.exceptions.core import ExceptionType
from backend.src.models_schema.user.user import User
from backend.src.services import user as user_service
from backend.tests.utils.validators import (
    validate_response_contents,
    validate_status_code,
)


def new_user(email: str) -> dict:
    return {"username": "someone", "email": email, "password": "long-enough-password"}


async def count_users(session: AsyncSession, email: str) -> int:
    query = select(func.count()).where(func.lower(User.email) == email.lower())
    return (await session.execute(query)).scalar_one()


# ----- ONE ACCOUNT PER EMAIL ----- #


async def test_an_email_in_another_case_is_taken(
    client: AsyncClient, register_user_test: User
):
    response = await client.post("/api/user/register", json=new_user("TEST@gmail.com"))

    validate_status_code(response, 409)
    validate_response_contents(response, {"exception_type": ExceptionType.TAKEN_INFO})


async def test_login_ignores_the_case_of_the_email(
    client: AsyncClient, register_user_test: User
):
    response = await client.post(
        "/api/login",
        data={"username": "Test@Gmail.com", "password": "test-password"},
    )

    validate_status_code(response, 200)


async def test_the_database_refuses_a_second_account_that_passed_the_check(
    client: AsyncClient, session: AsyncSession, register_user_test: User, monkeypatch
):
    """Two sign-ups sent at the same moment both pass the check: the index decides."""

    async def check_passes(*args, **kwargs):
        return None

    monkeypatch.setattr(user_service, "check_email_exists", check_passes)

    response = await client.post("/api/user/register", json=new_user("Test@gmail.com"))

    validate_status_code(response, 409)
    validate_response_contents(response, {"exception_type": ExceptionType.TAKEN_INFO})
    assert await count_users(session, "test@gmail.com") == 1


async def test_changing_to_another_accounts_email_in_another_case_is_refused(
    client: AsyncClient, register_user_custom, login_user_custom
):
    await register_user_custom("first")
    await register_user_custom("second")
    await login_user_custom("second")

    response = await client.patch("/api/user/me", json={"email": "FIRST@gmail.com"})

    validate_status_code(response, 409)


async def test_changing_only_the_case_of_your_own_email_is_allowed(
    client: AsyncClient, register_user_test: User, login_user_test
):
    response = await client.patch("/api/user/me", json={"email": "Test@gmail.com"})

    validate_status_code(response, 200)


# ----- INTERACTIONS PER ACCOUNT ----- #


async def test_interactions_stop_at_the_limit_and_deleted_ones_do_not_count(
    client: AsyncClient,
    register_user_test: User,
    login_user_test,
    create_interaction_custom,
    monkeypatch,
):
    monkeypatch.setattr(settings, "MAX_INTERACTIONS_PER_USER", 2)
    first = await create_interaction_custom(register_user_test, "first")
    await create_interaction_custom(register_user_test, "second")
    body = {"name": "third", "description": "..."}

    refused = await client.post("/api/interaction/create", json=body)
    validate_status_code(refused, 409)
    validate_response_contents(refused, {"exception_type": ExceptionType.LIMIT_REACHED})

    validate_status_code(await client.delete(f"/api/interaction/{first.id}"), 204)
    validate_status_code(await client.post("/api/interaction/create", json=body), 200)


async def test_the_interaction_limit_is_per_account(
    client: AsyncClient,
    register_user_custom,
    login_user_custom,
    create_interaction_custom,
    monkeypatch,
):
    monkeypatch.setattr(settings, "MAX_INTERACTIONS_PER_USER", 1)
    other = await register_user_custom("other")
    await create_interaction_custom(other, "other")
    await register_user_custom("me")
    await login_user_custom("me")

    response = await client.post(
        "/api/interaction/create", json={"name": "mine", "description": "..."}
    )

    validate_status_code(response, 200)


# ----- NOTES PER ACCOUNT ----- #


async def test_notes_stop_at_the_limit_across_interactions(
    client: AsyncClient,
    register_user_test: User,
    login_user_test,
    create_interaction_custom,
    monkeypatch,
):
    monkeypatch.setattr(settings, "MAX_NOTES_PER_USER", 1)
    first = await create_interaction_custom(register_user_test, "first")
    second = await create_interaction_custom(register_user_test, "second")
    note = {"name": "note", "description": "", "content": "text"}

    validate_status_code(
        await client.post(f"/api/note/{first.id}/upload", json=note), 200
    )
    refused = await client.post(f"/api/note/{second.id}/upload", json=note)

    validate_status_code(refused, 409)
    validate_response_contents(refused, {"exception_type": ExceptionType.LIMIT_REACHED})


async def test_other_accounts_notes_do_not_count(
    client: AsyncClient,
    register_user_custom,
    login_user_custom,
    create_interaction_custom,
    monkeypatch,
):
    monkeypatch.setattr(settings, "MAX_NOTES_PER_USER", 1)
    other = await register_user_custom("other")
    await login_user_custom("other")
    other_interaction = await create_interaction_custom(other, "other")
    note = {"name": "note", "description": "", "content": "text"}
    validate_status_code(
        await client.post(f"/api/note/{other_interaction.id}/upload", json=note), 200
    )

    me = await register_user_custom("me")
    await login_user_custom("me")
    mine = await create_interaction_custom(me, "mine")

    validate_status_code(
        await client.post(f"/api/note/{mine.id}/upload", json=note), 200
    )
