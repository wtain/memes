"""`provision.sh serving <env>` on a THROWAWAY pgvector container: it opens a seeded database for serving and refuses one that is not ready
(A8 rehearsal finding 7: this was a hand-typed ALTER DATABASE). Container `p5d-serving-<hex>`, removed in `finally`; skipped without
docker. Never touches ocrdb_test or a live database."""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from tools.staging import git_bash

ROOT = Path(__file__).resolve().parents[3]
PROD = ROOT / "deploy" / "prod"
DB = "memes_it"


def _docker(*args, input_text=None, check=True):
    return subprocess.run(["docker", *args], input=input_text, capture_output=True, text=True, check=check, timeout=240)


@pytest.fixture(scope="module")
def container():
    if shutil.which("docker") is None or _docker("info", check=False).returncode != 0:
        pytest.skip("docker is not usable")
    image = yaml.safe_load((PROD / "compose.yaml").read_text(encoding="utf-8"))["services"]["db"]["image"]
    name = f"p5d-serving-{secrets.token_hex(4)}"
    try:
        _docker("run", "-d", "--name", name, "-e", f"POSTGRES_PASSWORD={secrets.token_hex(12)}", image)
        for _ in range(90):  # the TCP listener only opens on the final server, after initdb's temporary one
            if _docker("exec", name, "pg_isready", "-q", "-h", "127.0.0.1", check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            pytest.skip("the throwaway postgres did not come up")
        yield name
    finally:
        _docker("rm", "-f", "-v", name, check=False)


def _sql(container, sql, db=DB):
    return _docker("exec", "-i", "-u", "postgres", container, "psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-d", db, input_text=sql).stdout.strip()


def _required_indexes():
    from sync.promote.preconditions import rebuildable_indexes

    return sorted(n for names in rebuildable_indexes().values() for n in names)


@pytest.fixture
def database(container):
    _sql(container, f"DROP DATABASE IF EXISTS {DB} WITH (FORCE);\nCREATE DATABASE {DB};\n"
                    f"ALTER DATABASE {DB} SET memes.environment = 'it';\nALTER DATABASE {DB} SET memes.state = 'seeding';", db="postgres")
    _sql(container, "CREATE TABLE images (id int, status text);\nINSERT INTO images VALUES (1, 'active');\nCREATE TABLE t (v int);\n"
                    + "".join(f"CREATE INDEX {name} ON t (v);\n" for name in _required_indexes()))
    return container


def _serving(container, env="it"):
    run = subprocess.run([git_bash(), (PROD / "postgres" / "provision.sh").as_posix(), "serving", env], capture_output=True, text=True,
                         env=dict(os.environ, MEMES_DB_CONTAINER=container, MSYS_NO_PATHCONV="1"), timeout=240)
    return run.returncode, run.stdout + run.stderr


def _state(container):
    return _sql(container, "SELECT current_setting('memes.state', true)")


def test_a_seeded_database_is_opened_for_serving_and_a_second_run_says_so(database):
    code, out = _serving(database)
    assert code == 0 and _state(database) == "serving", out
    code, out = _serving(database)
    assert code == 0 and "already serving" in out


@pytest.mark.parametrize("break_it,says", [
    ("DELETE FROM images", "no active images"),
    ("DROP INDEX ix_tags_value_trgm", "ix_tags_value_trgm"),
    ("DROP TABLE images", "migrate"),
    ("UPDATE pg_index SET indisvalid = false WHERE indexrelid = 'ix_tags_value_trgm'::regclass", "ix_tags_value_trgm"),
])
def test_a_database_that_is_not_ready_stays_seeding(database, break_it, says):
    _sql(database, break_it)
    code, out = _serving(database)
    assert code != 0 and says in out and _state(database) == "seeding", out


def test_another_environment_s_database_is_refused(database):
    _sql(database, f"ALTER DATABASE {DB} SET memes.environment = 'general'", db="postgres")
    code, out = _serving(database)
    assert code != 0 and "marker" in out and _state(database) == "seeding", out
