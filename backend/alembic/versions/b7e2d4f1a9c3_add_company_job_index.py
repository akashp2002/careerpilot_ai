"""Add the company job-board index

Revision ID: b7e2d4f1a9c3
Revises: 9a3f1c2d7e41
Create Date: 2026-12-11

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2d4f1a9c3"
down_revision: Union[str, Sequence[str], None] = "9a3f1c2d7e41"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "company_jobs",
        sa.Column("id", sa.String(200), primary_key=True),
        sa.Column("ats", sa.String(20), nullable=False),
        sa.Column("board", sa.String(100), nullable=False),
        sa.Column("company", sa.String(200), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("title_norm", sa.String(400), nullable=False),
        sa.Column("location", sa.String(500), nullable=False, server_default=""),
        sa.Column("is_remote", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("url", sa.String(1000), nullable=False),
        sa.Column("salary_min", sa.Float()),
        sa.Column("salary_max", sa.Float()),
        sa.Column("salary_currency", sa.String(3)),
        sa.Column("posted_at", sa.DateTime()),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_company_jobs_board", "company_jobs", ["board"])
    op.create_table(
        "company_board_sync",
        sa.Column("board_key", sa.String(130), primary_key=True),
        sa.Column("company", sa.String(200), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime()),
        sa.Column("last_success_at", sa.DateTime()),
        sa.Column("jobs_listed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("jobs_kept", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(300)),
    )


def downgrade() -> None:
    op.drop_table("company_board_sync")
    op.drop_index("ix_company_jobs_board", table_name="company_jobs")
    op.drop_table("company_jobs")
