"""Alembic migrations build exactly the schema the ORM models declare.

The rest of the suite creates tables with ``Base.metadata.create_all``, so a
column added to a model without a migration only fails in a real database.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from app.db.models import Base

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def _config() -> Config:
    # No ini file: env.py would otherwise reconfigure logging for the suite.
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    return cfg


def test_upgrade_matches_models_and_downgrade_removes_everything(tmp_path, monkeypatch):
    db_file = tmp_path / "migrated.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    cfg = _config()
    engine = sa.create_engine(f"sqlite:///{db_file}")

    try:
        command.upgrade(cfg, "head")
        inspector = sa.inspect(engine)
        tables = set(inspector.get_table_names())
        for table in Base.metadata.sorted_tables:
            assert table.name in tables, f"no migration creates {table.name}"
            migrated = {c["name"] for c in inspector.get_columns(table.name)}
            declared = {c.name for c in table.columns}
            assert migrated == declared, (
                f"{table.name}: missing {sorted(declared - migrated)}, "
                f"extra {sorted(migrated - declared)}"
            )

        command.downgrade(cfg, "base")
        assert set(sa.inspect(engine).get_table_names()) <= {"alembic_version"}
    finally:
        engine.dispose()
