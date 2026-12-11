"""Add resume intake fields to candidate profiles

Revision ID: 9a3f1c2d7e41
Revises: 4c7a63283e31
Create Date: 2026-12-11

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '9a3f1c2d7e41'
down_revision: Union[str, Sequence[str], None] = '4c7a63283e31'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('candidate_profiles', sa.Column('partial_count', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('candidate_profiles', sa.Column('skill_sources', sa.JSON(), nullable=True))
    op.add_column('candidate_profiles', sa.Column('intake_warnings', sa.JSON(), nullable=True))
    op.add_column('candidate_profiles', sa.Column('source_format', sa.String(length=10), nullable=True))
    op.add_column('candidate_profiles', sa.Column('text_sha256', sa.String(length=64), nullable=True))
    op.add_column('candidate_profiles', sa.Column('parser_version', sa.String(length=16), nullable=True))


def downgrade() -> None:
    for column in ('parser_version', 'text_sha256', 'source_format', 'intake_warnings', 'skill_sources', 'partial_count'):
        op.drop_column('candidate_profiles', column)
