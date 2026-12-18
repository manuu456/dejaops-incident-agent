import os
from pathlib import Path
import subprocess
import sys

import pytest
import sqlalchemy as sa


pytest.importorskip("alembic")


@pytest.mark.parametrize("legacy", [False, True])
def test_baseline_upgrade_and_repeat_preserve_schema(tmp_path, legacy):
    root = Path(__file__).resolve().parents[2]
    db_path = tmp_path / "migration.db"
    url = f"sqlite:///{db_path.as_posix()}"
    env = {**os.environ, "DATABASE_URL": url, "DEMO_MODE": "false"}
    engine = sa.create_engine(url)
    if legacy:
        # Reproduce the previous automatic-schema startup without touching any
        # developer database. Create the schema in the isolated process.
        subprocess.run([
            sys.executable, "-c",
            "from backend.app.db import Base,engine; from backend.app import models,auth; "
            "Base.metadata.create_all(engine)"
        ], cwd=root, env=env, check=True)
        with engine.begin() as connection:
            connection.execute(sa.text(
                "INSERT INTO incidents (id, display_id, service, environment, title, symptoms, logs, status) "
                "VALUES ('preserved','INC-99','svc','test','Legacy incident','existing evidence','','OPEN')"
            ))
    for _ in range(2):
        subprocess.run([
            sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", "upgrade", "head"
        ], cwd=root, env=env, check=True)
    assert {"incidents", "users", "login_sessions", "incident_diagnoses", "actions", "agent_steps",
            "changes", "checks", "alembic_version"} <= set(sa.inspect(engine).get_table_names())
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    head = ScriptDirectory.from_config(Config(str(root / "backend" / "alembic.ini"))).get_current_head()
    with engine.connect() as connection:
        assert connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == head
        if legacy:
            assert connection.execute(sa.text("SELECT title FROM incidents WHERE id='preserved'")).scalar_one() == "Legacy incident"
    engine.dispose()


def test_baseline_refuses_incompatible_legacy_schema(tmp_path):
    root = Path(__file__).resolve().parents[2]
    url = f"sqlite:///{(tmp_path / 'incompatible.db').as_posix()}"
    engine = sa.create_engine(url)
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE incidents (id TEXT PRIMARY KEY, title TEXT)"))
        connection.execute(sa.text("INSERT INTO incidents VALUES ('legacy','Preserve me')"))
    result = subprocess.run([
        sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", "upgrade", "head"
    ], cwd=root, env={**os.environ, "DATABASE_URL": url, "DEMO_MODE": "false"}, capture_output=True, text=True)
    assert result.returncode != 0
    assert "incompatible columns" in result.stderr
    with engine.connect() as connection:
        assert connection.execute(sa.text("SELECT title FROM incidents WHERE id='legacy'")).scalar_one() == "Preserve me"
    engine.dispose()
