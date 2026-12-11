"""Guest accounts for the demo, with what each guest has used

Revision ID: e5f1a3c7d9b2
Revises: d4e8f2a6c1b3
Create Date: 2026-12-11

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e5f1a3c7d9b2"
down_revision: Union[str, Sequence[str], None] = "d4e8f2a6c1b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("is_guest", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("guest_searches", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("guest_explanations", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("guest_uploads", sa.Integer(), nullable=False, server_default="0"))
    op.create_index("ix_users_is_guest", "users", ["is_guest"])


def downgrade() -> None:
    op.drop_index("ix_users_is_guest", table_name="users")
    for column in ("guest_uploads", "guest_explanations", "guest_searches", "is_guest"):
        op.drop_column("users", column)
