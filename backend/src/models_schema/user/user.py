from datetime import datetime
from typing import TYPE_CHECKING, Annotated

from pydantic import BeforeValidator, EmailStr
from sqlalchemy import Index, text
from sqlmodel import Column, DateTime, Field, Relationship, SQLModel

from backend.src.models_schema.miscellaneous.utils import beva_forbid_none

if TYPE_CHECKING:
    from backend.src.models_schema.interaction.interaction import Interaction
    from backend.src.models_schema.study_progress.assessment import StudyAssessment
    from backend.src.models_schema.user.check_in import CheckIn

# Applies to new accounts and new passwords only: existing passwords still log in
MIN_PASSWORD_LENGTH = 8

# ----- BASE ----- #


class UserBase(SQLModel):
    username: Annotated[str, Field(min_length=1)]
    email: EmailStr
    description: str


# ----- INPUT ----- #


class UserInput(UserBase):
    username: Annotated[str, Field(min_length=1, max_length=100)]
    password: Annotated[str, Field(min_length=MIN_PASSWORD_LENGTH)]
    description: Annotated[str, Field(max_length=2000)] = ""


# ----- OUTPUT ----- #


class UserOutput(UserBase):
    id: int
    created_at: datetime

    login_streak: int
    longest_login_streak: int


# ----- UPDATE ----- #


class UserUpdate(UserBase):
    username: Annotated[
        str | None,
        BeforeValidator(beva_forbid_none),
        Field(min_length=1, max_length=100),
    ] = None
    email: Annotated[EmailStr | None, BeforeValidator(beva_forbid_none)] = None
    description: Annotated[
        str | None,
        BeforeValidator(beva_forbid_none),
        Field(min_length=1, max_length=2000),
    ] = None


class UserPasswordChange(SQLModel):
    old_password: str
    new_password: Annotated[str, Field(min_length=MIN_PASSWORD_LENGTH)]


# ----- TABLE MODEL ----- #


class User(UserBase, table=True):
    # One account per email, ignoring case: phone keyboards often capitalize the
    # first letter, and two accounts that differ only in case confuse everyone.
    # The database enforces it, so two sign-ups sent at the same moment cannot both win.
    __table_args__ = (Index("uq_user_email_lower", text("lower(email)"), unique=True),)

    id: Annotated[int | None, Field(primary_key=True, nullable=False)] = None

    hashed_password: str
    # Part of every token: raising it signs out all earlier logins
    token_version: Annotated[int, Field(sa_column_kwargs={"server_default": "0"})] = 0
    login_streak: int = 0
    longest_login_streak: int = 0

    created_at: Annotated[
        datetime,
        Field(
            sa_column=Column(DateTime(timezone=True)),
        ),
    ]

    interactions: list["Interaction"] = Relationship(back_populates="user")
    check_ins: list["CheckIn"] = Relationship(back_populates="user")
    assessments: list["StudyAssessment"] = Relationship(back_populates="user")
