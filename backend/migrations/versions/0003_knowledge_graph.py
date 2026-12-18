"""Knowledge graph tables: entities, relationships, entity↔session links.

Revision ID: 0003_knowledge_graph
Revises: 0002_turn_compressed_context
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_knowledge_graph"
down_revision: Union[str, None] = "0002_turn_compressed_context"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "knowledge_entities",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("mention_count", sa.Integer(), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", "name", name="ux_knowledge_entities_user_name"),
    )
    op.create_index("ix_knowledge_entities_user_id", "knowledge_entities", ["user_id"])

    op.create_table(
        "knowledge_relationships",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_entity_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("target_entity_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("context", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_entity_id"], ["knowledge_entities.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["target_entity_id"], ["knowledge_entities.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"], ["research_sessions.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_knowledge_relationships_user_id", "knowledge_relationships", ["user_id"]
    )
    op.create_index(
        "ix_knowledge_relationships_source_entity_id",
        "knowledge_relationships",
        ["source_entity_id"],
    )
    op.create_index(
        "ix_knowledge_relationships_target_entity_id",
        "knowledge_relationships",
        ["target_entity_id"],
    )
    op.create_index(
        "ix_knowledge_relationships_session_id",
        "knowledge_relationships",
        ["session_id"],
    )

    op.create_table(
        "knowledge_entity_sessions",
        sa.Column("entity_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("entity_id", "session_id"),
        sa.ForeignKeyConstraint(
            ["entity_id"], ["knowledge_entities.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"], ["research_sessions.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_knowledge_entity_sessions_session_id",
        "knowledge_entity_sessions",
        ["session_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_knowledge_entity_sessions_session_id",
        table_name="knowledge_entity_sessions",
    )
    op.drop_table("knowledge_entity_sessions")

    op.drop_index(
        "ix_knowledge_relationships_session_id", table_name="knowledge_relationships"
    )
    op.drop_index(
        "ix_knowledge_relationships_target_entity_id",
        table_name="knowledge_relationships",
    )
    op.drop_index(
        "ix_knowledge_relationships_source_entity_id",
        table_name="knowledge_relationships",
    )
    op.drop_index(
        "ix_knowledge_relationships_user_id", table_name="knowledge_relationships"
    )
    op.drop_table("knowledge_relationships")

    op.drop_index("ix_knowledge_entities_user_id", table_name="knowledge_entities")
    op.drop_table("knowledge_entities")
