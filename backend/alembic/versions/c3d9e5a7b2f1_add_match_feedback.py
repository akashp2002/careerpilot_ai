"""Add thumbs up/down feedback on ranked jobs

Revision ID: c3d9e5a7b2f1
Revises: b7e2d4f1a9c3
Create Date: 2026-12-11

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3d9e5a7b2f1"
down_revision: Union[str, Sequence[str], None] = "b7e2d4f1a9c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "match_feedback",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", sa.String(100), nullable=False),
        sa.Column("job_id", sa.String(200), nullable=False),
        sa.Column("verdict", sa.Integer(), nullable=False),
        sa.Column("tier", sa.String(10)),
        sa.Column("score", sa.Float()),
        sa.Column("signals", sa.JSON()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "session_id", "job_id", name="uq_match_feedback_job"),
    )
    op.create_index("ix_match_feedback_user_id", "match_feedback", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_match_feedback_user_id", table_name="match_feedback")
    op.drop_table("match_feedback")
