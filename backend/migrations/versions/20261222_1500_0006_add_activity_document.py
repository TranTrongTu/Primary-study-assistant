"""add study_activity.document_id

Revision ID: 0006
Revises: 0005
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Null for the activities made before this: their source is not known
    op.execute(
        "ALTER TABLE study_activity ADD COLUMN IF NOT EXISTS document_id INTEGER "
        "REFERENCES document (id) ON DELETE SET NULL"
    )


def downgrade() -> None:
    op.drop_column("study_activity", "document_id")
