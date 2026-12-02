"""Migration validation (B7). The rest of the suite builds its schema with `Base.metadata.create_all`, so without
this file a model change with a missing or wrong Alembic migration would pass CI and break the deploy's
`alembic upgrade head`.

Runs against a separate scratch database (`<test db>_migrations`), created and dropped here, so it never touches
the schema the other tests use.
"""

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

import app.models  # noqa: F401 - registers every table on Base.metadata
from app.core.config import settings
from app.core.db import Base, engine

BACKEND = __import__("pathlib").Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def migration_db():
    url = engine.url.set(database=f"{engine.url.database}_migrations")
    admin = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    saved = settings.database_url
    # alembic/env.py reads settings.database_url when a command runs.
    settings.database_url = url.render_as_string(hide_password=False)
    try:
        yield url
    finally:
        settings.database_url = saved
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        admin.dispose()


def _cfg() -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    return cfg


def test_single_head():
    heads = ScriptDirectory.from_config(_cfg()).get_heads()
    assert len(heads) == 1, f"multiple Alembic heads {heads}: merge them before deploying"


def test_upgrade_head_matches_models(migration_db):
    command.upgrade(_cfg(), "head")
    eng = create_engine(migration_db)
    try:
        with eng.connect() as conn:
            ctx = MigrationContext.configure(conn, opts={"compare_type": True, "compare_server_default": False})
            diff = compare_metadata(ctx, Base.metadata)
            tables = set(inspect(conn).get_table_names())
    finally:
        eng.dispose()
    assert not diff, "models and migrations disagree; run `alembic revision --autogenerate`:\n" + "\n".join(
        map(str, diff))
    assert set(Base.metadata.tables) <= tables


def test_downgrade_base_and_upgrade_again(migration_db):
    """Every migration's downgrade runs, and the chain re-applies cleanly afterwards."""
    cfg = _cfg()
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    eng = create_engine(migration_db)
    try:
        with eng.connect() as conn:
            left = set(inspect(conn).get_table_names()) - {"alembic_version"}
    finally:
        eng.dispose()
    assert not left, f"downgrade to base left tables behind: {sorted(left)}"
    command.upgrade(cfg, "head")
