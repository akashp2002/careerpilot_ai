"""Search summaries for the history page, and saved jobs

Revision ID: f6a2b4d8e0c1
Revises: e5f1a3c7d9b2
Create Date: 2026-12-12

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f6a2b4d8e0c1"
down_revision: Union[str, Sequence[str], None] = "e5f1a3c7d9b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("search_runs", sa.Column("summary", sa.JSON(), nullable=True))
    op.create_index("ix_search_runs_user_id", "search_runs", ["user_id"])
    op.create_table(
        "saved_jobs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_id", sa.String(200), nullable=False),
        sa.Column("job", sa.JSON(), nullable=False),
        sa.Column("saved_at", sa.DateTime(), nullable=False),
        sa.Column("applied_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("user_id", "job_id", name="uq_saved_jobs_job"),
    )


def downgrade() -> None:
    op.drop_table("saved_jobs")
    op.drop_index("ix_search_runs_user_id", table_name="search_runs")
    op.drop_column("search_runs", "summary")
