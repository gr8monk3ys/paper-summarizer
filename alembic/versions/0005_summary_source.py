"""Store the text each summary was made from.

Revision ID: 0005_summary_source
Revises: 0004_user_settings
Create Date: 2026-12-26
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0005_summary_source"
down_revision = "0004_user_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "summarysource",
        sa.Column("summary_id", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["summary_id"], ["summary.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("summary_id"),
    )


def downgrade() -> None:
    op.drop_table("summarysource")
