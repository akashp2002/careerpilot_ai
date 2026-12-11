"""Remember the job each vote was on, and track runs so interrupted ones resume

Revision ID: d4e8f2a6c1b3
Revises: c3d9e5a7b2f1
Create Date: 2026-12-11

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4e8f2a6c1b3"
down_revision: Union[str, Sequence[str], None] = "c3d9e5a7b2f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("match_feedback", sa.Column("job", sa.JSON()))
    op.create_table(
        "search_runs",
        sa.Column("session_id", sa.String(100), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("resume_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_search_runs_status", "search_runs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_search_runs_status", table_name="search_runs")
    op.drop_table("search_runs")
    op.drop_column("match_feedback", "job")
