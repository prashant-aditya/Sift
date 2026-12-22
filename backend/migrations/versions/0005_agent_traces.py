"""Agent reasoning traces (Sprint 12, CP-4.5.2).

Revision ID: 0005_agent_traces
Revises: 0004_schedules_sharing_notifications
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_agent_traces"
down_revision: Union[str, None] = "0004_schedules_sharing_notifications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_traces",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("turn_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("agent_type", sa.String(length=32), nullable=False),
        sa.Column("iterations", sa.JSON(), nullable=False),
        sa.Column("total_iterations", sa.Integer(), nullable=False),
        sa.Column("total_duration_ms", sa.Integer(), nullable=False),
        sa.Column("final_confidence", sa.Float(), nullable=False),
        sa.Column("tools_used", sa.JSON(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"], ["research_sessions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["turn_id"], ["research_turns.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_agent_traces_turn_id", "agent_traces", ["turn_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_traces_turn_id", table_name="agent_traces")
    op.drop_table("agent_traces")
