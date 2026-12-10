"""add user.token_version

Revision ID: 0004
Revises: 0003
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0004"
down_revision: Union[str, Sequence[str], None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # IF NOT EXISTS: a database from before migrations may already have the column
    op.execute(
        'ALTER TABLE "user" ADD COLUMN IF NOT EXISTS '
        "token_version INTEGER NOT NULL DEFAULT 0"
    )


def downgrade() -> None:
    op.drop_column("user", "token_version")
