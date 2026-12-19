"""Why a job was passed on, and the preferences a user saved

Revision ID: c9e5a1f3d7b4
Revises: b8d4f0c2e6a3
Create Date: 2026-12-19

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c9e5a1f3d7b4"
down_revision: Union[str, Sequence[str], None] = "b8d4f0c2e6a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("match_feedback", sa.Column("reason", sa.String(30), nullable=True))
    op.add_column("match_feedback", sa.Column("reason_detail", sa.String(100), nullable=True))
    op.create_table(
        "user_preferences",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("value", sa.String(100), nullable=False),
        sa.Column("value_key", sa.String(100), nullable=False),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("from_job", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "kind", "value_key", name="uq_user_preferences_value"),
    )


def downgrade() -> None:
    op.drop_table("user_preferences")
    op.drop_column("match_feedback", "reason_detail")
    op.drop_column("match_feedback", "reason")
