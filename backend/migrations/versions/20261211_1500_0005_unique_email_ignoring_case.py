"""one account per email, ignoring case

Revision ID: 0005
Revises: 0004
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, Sequence[str], None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Fail with a clear message instead of Postgres' "could not create unique index".
    # Only counts and ids are printed: the emails themselves stay out of the deploy log.
    duplicates = (
        op.get_bind()
        .execute(
            sa.text(
                'SELECT lower(email) AS email, array_agg(id ORDER BY id) AS ids FROM "user" '
                "GROUP BY lower(email) HAVING count(*) > 1"
            )
        )
        .all()
    )
    if duplicates:
        groups = "; ".join(str(list(row.ids)) for row in duplicates)
        raise RuntimeError(
            f"{len(duplicates)} email(s) are used by more than one account "
            f"(user ids per email: {groups}). Merge or rename those accounts, "
            "then deploy again."
        )

    # IF NOT EXISTS: a database built by create_all() from the current models has it
    op.create_index(
        "uq_user_email_lower",
        "user",
        [sa.text("lower(email)")],
        unique=True,
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("uq_user_email_lower", table_name="user")
