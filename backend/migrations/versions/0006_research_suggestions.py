"""Proactive research suggestions (Sprint 13, CP-4.6.1).

Revision ID: 0006_research_suggestions
Revises: 0005_agent_traces
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0006_research_suggestions"
down_revision: Union[str, None] = "0005_agent_traces"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "research_suggestions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("reasoning", sa.Text(), nullable=False),
        sa.Column("suggested_query", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["session_id"], ["research_sessions.id"], ondelete="SET NULL"
        ),
        sa.UniqueConstraint(
            "user_id", "dedupe_key", name="ux_research_suggestions_user_key"
        ),
    )
    op.create_index(
        "ix_research_suggestions_user_status",
        "research_suggestions",
        ["user_id", "status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_research_suggestions_user_status", table_name="research_suggestions"
    )
    op.drop_table("research_suggestions")
