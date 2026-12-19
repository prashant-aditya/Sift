"""Scheduled research, notifications and collaborative sessions (Sprint 10).

Revision ID: 0004_schedules_sharing_notifications
Revises: 0003_knowledge_graph
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0004_schedules_sharing_notifications"
down_revision: Union[str, None] = "0003_knowledge_graph"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "research_schedules",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("query_template", sa.Text(), nullable=False),
        sa.Column("topics", sa.JSON(), nullable=False),
        sa.Column("frequency", sa.String(length=16), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("depth", sa.String(length=16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("last_run", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_results", sa.JSON(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_research_schedules_user_id", "research_schedules", ["user_id"])

    # Batch mode so SQLite can add the foreign key (it rebuilds the table).
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("email", sa.String(length=320), nullable=True))

    with op.batch_alter_table("research_sessions") as batch:
        batch.add_column(
            sa.Column("tags", sa.JSON(), nullable=False, server_default=sa.text("'[]'"))
        )
        batch.add_column(sa.Column("schedule_id", sa.Uuid(as_uuid=True), nullable=True))
        batch.create_foreign_key(
            "fk_research_sessions_schedule_id",
            "research_schedules",
            ["schedule_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_research_sessions_schedule_id", ["schedule_id"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("suggestion_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("suggestion_query", sa.Text(), nullable=True),
        sa.Column("is_read", sa.Boolean(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["session_id"], ["research_sessions.id"], ondelete="SET NULL"
        ),
    )
    op.create_index(
        "ix_notifications_user_created", "notifications", ["user_id", "created_at"]
    )

    op.create_table(
        "session_collaborators",
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("session_id", "user_id"),
        sa.ForeignKeyConstraint(
            ["session_id"], ["research_sessions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_session_collaborators_user_id", "session_collaborators", ["user_id"]
    )

    op.create_table(
        "session_share_links",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("token", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["session_id"], ["research_sessions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("token", name="ux_session_share_links_token"),
    )
    op.create_index(
        "ix_session_share_links_session_id", "session_share_links", ["session_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_session_share_links_session_id", table_name="session_share_links")
    op.drop_table("session_share_links")
    op.drop_index(
        "ix_session_collaborators_user_id", table_name="session_collaborators"
    )
    op.drop_table("session_collaborators")
    op.drop_index("ix_notifications_user_created", table_name="notifications")
    op.drop_table("notifications")

    with op.batch_alter_table("research_sessions") as batch:
        batch.drop_index("ix_research_sessions_schedule_id")
        batch.drop_constraint("fk_research_sessions_schedule_id", type_="foreignkey")
        batch.drop_column("schedule_id")
        batch.drop_column("tags")

    with op.batch_alter_table("users") as batch:
        batch.drop_column("email")

    op.drop_index("ix_research_schedules_user_id", table_name="research_schedules")
    op.drop_table("research_schedules")
