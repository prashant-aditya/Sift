"""Add research_turns.compressed_context, which the model already declares.

The ORM column was added with follow-up context compression, but 0001 never
created it, so saving a turn failed on migrated databases.

Revision ID: 0002_turn_compressed_context
Revises: 0001_initial_sessions
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0002_turn_compressed_context"
down_revision: Union[str, None] = "0001_initial_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "research_turns", sa.Column("compressed_context", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    with op.batch_alter_table("research_turns") as batch:
        batch.drop_column("compressed_context")
