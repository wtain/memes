"""tools.staging clone-dev (A0 task 4): the dev clone database. A fake runner and a temporary root with fake env files only: nothing here
starts docker, runs pg_dump or opens a live database, and the real environments/.env.* files are never read."""
import os
import subprocess
from urllib.parse import urlsplit

import pytest
from dotenv import dotenv_values

from tools import staging
from tools import staging_steps as steps

LIVE_RW = "postgresql+asyncpg://ocr:live-write-secret-0123456789@localhost:5432/ocrdb_it"
LIVE_RO = "postgresql+asyncpg://ocr_readonly:live-read-secret-0123456789@localhost:5432/ocrdb_it"
LIVE_BASE = "H:/memes/it images"


class FakeRunner:
    def __init__(self, fail=None, on_run=None):
        self.fail = fail or {}
        self.steps = []
        self.on_run = on_run

    def run(self, step):
        self.steps.append(step)
        if self.on_run:
            self.on_run(step)
        return self.fail.get(step.name, 0)


def run(tmp_path, *argv, runner=None, is_tracked=lambda path: False):
    return staging.main(list(argv), root=tmp_path, runner=runner or FakeRunner(), port_in_use=lambda port, host="127.0.0.1": False,
                        is_tracked=is_tracked, confirm=lambda prompt: "")


def live_env(tmp_path, **values):
    values = {"APP_ENV": "it", "DATABASE_URL": LIVE_RW, "DATABASE_URL_READONLY": LIVE_RO, "BASE_PATH": LIVE_BASE, **values}
    path = tmp_path / "environments" / ".env.it"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items() if v is not None), encoding="utf-8")


@pytest.fixture(autouse=True)
def posix(monkeypatch):
    """The step lists below are the POSIX ones; the Windows ACL steps have their own tests (which switch is_windows back on)."""
    monkeypatch.setattr(steps, "is_windows", lambda: False)


@pytest.fixture
def ready(tmp_path):
    assert run(tmp_path, "init") == 0
    live_env(tmp_path)
    return steps.load_config(steps.env_file(tmp_path), root=tmp_path)


def written(tmp_path, name):
    return dotenv_values(tmp_path / "environments" / name)


def dump_step_url(step):
    """The connection the dump step makes, rebuilt from the libpq variables it passes (docker exec -e NAME takes the value from the
    step's environment)."""
    env = step.env
    return f"{env['PGUSER']}:{env['PGPASSWORD']}@{env['PGHOST']}:{env['PGPORT']}/{env['PGDATABASE']}"


# ------------------------------------------------------------------------------------------------------------------ source

def test_clone_uses_readonly_url_only(tmp_path, ready, capsys):
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", runner=runner) == 0
    assert [s.name for s in runner.steps] == ["devclone-up", "devclone-dump", "devclone-copy-out", "devclone-createdb",
                                              "devclone-restore", "devclone-readonly", "devclone-swap", "devclone-cleanup"]
    secrets = [LIVE_RW, "live-write-secret-0123456789", LIVE_RO, "live-read-secret-0123456789"]
    for s in runner.steps:
        for arg in s.argv:
            assert not any(secret in arg for secret in secrets), (s.name, "no URL or password in an argument list")
    for s in runner.steps:
        assert all("live-write-secret" not in value for value in s.env.values()), "the write-capable live URL is never used"
    by = {s.name: s for s in runner.steps}
    dump = by["devclone-dump"]
    ro = urlsplit(LIVE_RO)
    # the dump connects with exactly DATABASE_URL_READONLY, the loopback host rewritten to the workstation as seen from a container
    assert dump_step_url(dump) == f"{ro.username}:{ro.password}@host.docker.internal:{ro.port}/ocrdb_it"
    for key in ("PGUSER", "PGPASSWORD", "PGHOST", "PGPORT", "PGDATABASE"):
        assert dump.argv[dump.argv.index(key) - 1] == "-e", "passed by name; docker takes the value from the environment"
    assert dump.argv[:3] == ["docker", "exec", "-e"] and "memes-staging-it-devclone-1" in dump.argv
    tail = dump.argv[dump.argv.index("pg_dump"):]
    assert tail == ["pg_dump", "--format=custom", "--no-owner", "--no-privileges", "--file", "/tmp/devclone.dump"]
    # devclone only for clone-dev: its own compose profile
    up = by["devclone-up"].argv
    assert up[:4] == ["docker", "compose", "-p", "memes-staging-it"] and up[-6:] == ["--profile", "devclone", "up", "-d", "--wait",
                                                                                     "devclone"]
    copy = by["devclone-copy-out"].argv
    assert copy == ["docker", "cp", "memes-staging-it-devclone-1:/tmp/devclone.dump",
                    (tmp_path / "deploy" / "staging" / "state" / "devclone.dump").as_posix()]
    # restore and grants go to the staged database; only the swap touches the clone itself
    for name in ("devclone-createdb", "devclone-restore", "devclone-readonly"):
        assert not any(arg == "ocrdb_it_staging" or "ocrdb_it_staging " in arg or arg.endswith(" ocrdb_it_staging")
                       for arg in by[name].argv), name
    create = by["devclone-createdb"].argv
    assert create.index("DROP DATABASE IF EXISTS ocrdb_it_staging_new WITH (FORCE)") < create.index("CREATE DATABASE ocrdb_it_staging_new")
    restore = by["devclone-restore"].argv
    assert restore[restore.index("pg_restore"):] == ["pg_restore", "-U", "ocr", "-d", "ocrdb_it_staging_new", "--no-owner",
                                                    "--no-privileges", "--exit-on-error", "--single-transaction", "/tmp/devclone.dump"]
    readonly = by["devclone-readonly"].argv
    assert readonly[readonly.index("-d") + 1] == "ocrdb_it_staging_new"
    assert "GRANT CONNECT ON DATABASE ocrdb_it_staging_new TO ocr_readonly" in readonly
    swap = by["devclone-swap"].argv
    assert swap[swap.index("-d") + 1] == "postgres"
    assert swap.index("DROP DATABASE IF EXISTS ocrdb_it_staging WITH (FORCE)") < \
        swap.index("ALTER DATABASE ocrdb_it_staging_new RENAME TO ocrdb_it_staging")
    out = capsys.readouterr()
    for secret in secrets:
        assert secret not in out.out and secret not in out.err


def test_clone_restricts_the_written_env_files_on_windows(tmp_path, ready, monkeypatch):
    monkeypatch.setattr(steps, "is_windows", lambda: True)
    monkeypatch.setenv("USERNAME", "alice")
    seen = {}

    def on_run(step):  # the ACL steps run on files that already hold their content
        if step.name.endswith("-acl"):
            seen[step.name] = (tmp_path / "environments" / step.argv[1].replace("\\", "/").rsplit("/", 1)[1]).is_file()

    runner = FakeRunner(on_run=on_run)
    assert run(tmp_path, "clone-dev", runner=runner) == 0
    assert [s.name for s in runner.steps][-3:] == ["devclone-cleanup", "clone-env-acl", "clone-sync-acl"]
    by = {s.name: s for s in runner.steps}
    for name, path in (("clone-env-acl", steps.clone_env_file(tmp_path)), ("clone-sync-acl", steps.clone_sync_file(tmp_path))):
        assert by[name].argv == ["icacls", str(path), "/inheritance:r", "/grant:r", "alice:F"] and by[name].env == {}
    assert seen == {"clone-env-acl": True, "clone-sync-acl": True}


def test_clone_reports_a_failed_acl(tmp_path, ready, monkeypatch, capsys):
    monkeypatch.setattr(steps, "is_windows", lambda: True)
    assert run(tmp_path, "clone-dev", runner=FakeRunner(fail={"clone-sync-acl": 5})) == 1
    err = capsys.readouterr().err
    assert "clone-sync-acl" in err and ".env.it.staging.sync" in err and "Traceback" not in err


def test_clone_has_no_acl_steps_on_posix(tmp_path, ready):
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", runner=runner) == 0
    assert not [s for s in runner.steps if "acl" in s.name]


def test_clone_does_not_export_the_live_values(tmp_path, ready, monkeypatch):
    for key in ("DATABASE_URL", "DATABASE_URL_READONLY", "BASE_PATH"):
        monkeypatch.delenv(key, raising=False)
    assert run(tmp_path, "clone-dev") == 0
    for key in ("DATABASE_URL", "DATABASE_URL_READONLY", "BASE_PATH"):
        assert key not in os.environ


@pytest.mark.parametrize("missing", ["DATABASE_URL_READONLY", "BASE_PATH"])
def test_clone_refuses_when_readonly_url_missing(tmp_path, missing, capsys):
    assert run(tmp_path, "init") == 0
    live_env(tmp_path, **{missing: None})
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", runner=runner) == 2
    assert runner.steps == []
    err = capsys.readouterr().err
    assert missing in err and "Traceback" not in err
    assert not (tmp_path / "environments" / ".env.it.staging").exists()


def test_clone_refuses_without_the_live_env_file(tmp_path, capsys):
    assert run(tmp_path, "init") == 0
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", runner=runner) == 2
    assert runner.steps == [] and ".env.it" in capsys.readouterr().err


def other_checkout(tmp_path, **files):
    """A stand-in for <main checkout>/environments (fake values only); `files` maps an env name to its file's lines."""
    folder = tmp_path / "main-checkout" / "environments"
    folder.mkdir(parents=True)
    for env, values in files.items():
        (folder / f".env.{env}").write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
    return folder


OTHER_RO = LIVE_RO.replace("localhost", "other.lan")


def test_live_env_dir_reads_the_given_directory(tmp_path, capsys):
    assert run(tmp_path, "init") == 0  # no environments/.env.it in this (worktree) root
    live = other_checkout(tmp_path, it={"DATABASE_URL": LIVE_RW, "DATABASE_URL_READONLY": OTHER_RO, "BASE_PATH": "D:/other"})
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", "--live-env-dir", str(live), runner=runner) == 0
    assert {s.name: s for s in runner.steps}["devclone-dump"].env["PGHOST"] == "other.lan"
    assert written(tmp_path, ".env.it.staging")["BASE_PATH"] == "D:/other"
    # the outputs stay in the repo running the tool; nothing is written next to the live files
    assert sorted(p.name for p in live.iterdir()) == [".env.it"]
    out = capsys.readouterr()
    assert "live-read-secret" not in out.out + out.err


def test_live_env_dir_wins_over_the_repo_file(tmp_path):
    assert run(tmp_path, "init") == 0
    live_env(tmp_path)  # the repo's own file (would point at localhost)
    live = other_checkout(tmp_path, it={"DATABASE_URL_READONLY": OTHER_RO, "BASE_PATH": "D:/other"})
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", "--live-env-dir", str(live), runner=runner) == 0
    assert {s.name: s for s in runner.steps}["devclone-dump"].env["PGHOST"] == "other.lan"


def test_live_env_dir_must_exist(tmp_path, capsys):
    assert run(tmp_path, "init") == 0
    missing = tmp_path / "nowhere"
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", "--live-env-dir", str(missing), runner=runner) == 2
    assert runner.steps == []
    err = capsys.readouterr().err
    assert missing.as_posix() in err and "Traceback" not in err


def test_live_env_dir_must_hold_env_it(tmp_path, capsys):
    assert run(tmp_path, "init") == 0
    live = other_checkout(tmp_path, general={"DATABASE_URL": LIVE_RW})
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", "--live-env-dir", str(live), runner=runner) == 2
    assert runner.steps == []
    err = capsys.readouterr().err
    assert (live / ".env.it").as_posix() in err and "live-write-secret" not in err


@pytest.mark.parametrize("env", ["metal", "general"])
def test_clone_target_differs_from_every_live_environment(tmp_path, env, capsys):
    assert run(tmp_path, "init") == 0
    live = other_checkout(tmp_path, it={"DATABASE_URL_READONLY": LIVE_RO, "BASE_PATH": LIVE_BASE},
                          **{env: {"DATABASE_URL_READONLY": LIVE_RO.replace("/ocrdb_it", "/ocrdb_it_staging")}})
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", "--live-env-dir", str(live), runner=runner) == 2
    assert runner.steps == []
    err = capsys.readouterr().err
    assert f".env.{env}" in err and "ocrdb_it_staging" in err and "live-read-secret" not in err


def test_clone_refuses_a_readonly_url_equal_to_the_write_url(tmp_path, capsys):
    assert run(tmp_path, "init") == 0
    live_env(tmp_path, DATABASE_URL_READONLY=LIVE_RW)
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", runner=runner) == 2
    assert runner.steps == []
    err = capsys.readouterr().err
    assert "DATABASE_URL_READONLY" in err and "live-write-secret" not in err


@pytest.mark.parametrize("key", ["DATABASE_URL", "DATABASE_URL_READONLY"])
def test_clone_target_name_differs_from_live_db_name(tmp_path, key, capsys):
    assert run(tmp_path, "init") == 0
    url = (LIVE_RW if key == "DATABASE_URL" else LIVE_RO).replace("/ocrdb_it", "/ocrdb_it_staging")
    live_env(tmp_path, **{key: url})
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", runner=runner) == 2
    assert runner.steps == []
    assert "ocrdb_it_staging" in capsys.readouterr().err


def test_clone_target_is_the_profile_dev_database():
    assert steps.devclone_database() == "ocrdb_it_staging"


def test_non_loopback_source_host_is_kept(tmp_path):
    assert run(tmp_path, "init") == 0
    live_env(tmp_path, DATABASE_URL_READONLY=LIVE_RO.replace("localhost", "db.lan"))
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", runner=runner) == 0
    assert {s.name: s for s in runner.steps}["devclone-dump"].env["PGHOST"] == "db.lan"


# ------------------------------------------------------------------------------------------------------------------ outputs

def test_written_env_points_at_devclone_and_untracked(tmp_path, ready, capsys):
    (ready.state).mkdir(parents=True, exist_ok=True)

    def make_dump(step):
        if step.name == "devclone-copy-out":
            (ready.state / "devclone.dump").write_bytes(b"PGDMP")

    runner = FakeRunner(on_run=make_dump)
    assert run(tmp_path, "clone-dev", runner=runner) == 0
    dev = written(tmp_path, ".env.it.staging")
    assert set(dev) == {"APP_ENV", "DATABASE_URL", "DATABASE_URL_READONLY", "BASE_PATH"}
    assert dev["APP_ENV"] == "it" and dev["BASE_PATH"] == LIVE_BASE
    rw, ro = urlsplit(dev["DATABASE_URL"]), urlsplit(dev["DATABASE_URL_READONLY"])
    for url in (rw, ro):
        assert (url.hostname, url.port, url.path) == ("127.0.0.1", 15446, "/ocrdb_it_staging")
    assert rw.username == "ocr" and rw.password == ready.values["DEVCLONE_PASSWORD"]
    assert ro.username == "ocr_readonly" and ro.password == ready.values["DEVCLONE_RO_PASSWORD"]
    assert dev["DATABASE_URL"] != dev["DATABASE_URL_READONLY"]
    sync = written(tmp_path, ".env.it.staging.sync")
    assert sync == {"SYNC_WRITER_PASSWORD": ready.values["MEMES_PW_SYNC_W"], "SYNC_READER_PASSWORD": ready.values["MEMES_PW_SYNC_R"]}
    for name in (".env.it.staging", ".env.it.staging.sync"):
        assert b"\r" not in (tmp_path / "environments" / name).read_bytes()
    assert not (ready.state / "devclone.dump").exists(), "the dump (private data) is deleted after a successful restore"
    # the sync tools' profile guard accepts what was written (both URLs name sync.dev.database and nothing else)
    from sync.config import _database_names
    assert _database_names(tmp_path / "environments" / ".env.it.staging") == {"ocrdb_it_staging"}
    out = capsys.readouterr()
    for key in ("DEVCLONE_PASSWORD", "DEVCLONE_RO_PASSWORD", "MEMES_PW_SYNC_W", "MEMES_PW_SYNC_R"):
        assert ready.values[key] not in out.out and ready.values[key] not in out.err
    # the readonly role's password reaches psql through the environment (PGOPTIONS), never an argument
    readonly = {s.name: s for s in runner.steps}["devclone-readonly"]
    assert ready.values["DEVCLONE_RO_PASSWORD"] in readonly.env["PGOPTIONS"]
    assert all(ready.values["DEVCLONE_RO_PASSWORD"] not in arg for s in runner.steps for arg in s.argv)
    assert any("GRANT SELECT ON ALL TABLES IN SCHEMA public TO ocr_readonly" in arg for arg in readonly.argv)


def test_written_env_files_are_git_ignored():
    for name in (".env.it.staging", ".env.it.staging.sync"):
        path = steps.ROOT / "environments" / name
        assert subprocess.run(["git", "-C", str(steps.ROOT), "check-ignore", "-q", str(path)]).returncode == 0, name
    dump = steps.state_dir(steps.ROOT) / "devclone.dump"
    assert subprocess.run(["git", "-C", str(steps.ROOT), "check-ignore", "-q", str(dump)]).returncode == 0


def test_clone_refuses_tracked_env_files(tmp_path, ready, capsys):
    runner = FakeRunner()
    assert run(tmp_path, "clone-dev", runner=runner, is_tracked=lambda path: path.name == ".env.it.staging.sync") == 2
    assert runner.steps == [] and "tracked" in capsys.readouterr().err


def test_failed_restore_keeps_the_dump_and_writes_nothing(tmp_path, ready, capsys):
    ready.state.mkdir(parents=True, exist_ok=True)
    (ready.state / "devclone.dump").write_bytes(b"PGDMP")
    runner = FakeRunner(fail={"devclone-restore": 1})
    assert run(tmp_path, "clone-dev", runner=runner) == 1
    assert [s.name for s in runner.steps][-2:] == ["devclone-restore", "devclone-cleanup"]
    assert (ready.state / "devclone.dump").exists()
    assert not (tmp_path / "environments" / ".env.it.staging").exists()
    err = capsys.readouterr().err
    assert "staging: step devclone-restore failed" in err
    assert "previous clone" in err and "unchanged" in err and "copy of the dump removed" in err


@pytest.mark.parametrize("failing", ["devclone-dump", "devclone-createdb", "devclone-restore", "devclone-readonly"])
def test_failed_rerun_leaves_the_previous_clone_and_env_file(tmp_path, ready, failing, capsys):
    """A second clone-dev that fails before the swap never touched ocrdb_it_staging (no step before devclone-swap names it), and the
    env file that points at it is the old one, byte for byte."""
    assert run(tmp_path, "clone-dev") == 0
    env_path = tmp_path / "environments" / ".env.it.staging"
    sync_path = tmp_path / "environments" / ".env.it.staging.sync"
    before = env_path.read_bytes(), sync_path.read_bytes()
    runner = FakeRunner(fail={failing: 1})
    assert run(tmp_path, "clone-dev", runner=runner) == 1
    names = [s.name for s in runner.steps]
    assert "devclone-swap" not in names and names[-1] == "devclone-cleanup"
    for s in runner.steps:
        assert not any("DROP DATABASE IF EXISTS ocrdb_it_staging WITH" in arg for arg in s.argv), s.name
        assert not any("RENAME TO" in arg for arg in s.argv), s.name
    assert (env_path.read_bytes(), sync_path.read_bytes()) == before
    assert "previous clone (ocrdb_it_staging), if any" in capsys.readouterr().err


def test_failure_cleanup_is_best_effort(tmp_path, ready, capsys):
    runner = FakeRunner(fail={"devclone-up": 1, "devclone-cleanup": 1})
    assert run(tmp_path, "clone-dev", runner=runner) == 1
    assert [s.name for s in runner.steps] == ["devclone-up", "devclone-cleanup"]
    err = capsys.readouterr().err
    assert "could not be removed" in err and "rm -f /tmp/devclone.dump" in err
    assert "staging: step devclone-cleanup failed" not in err, "the best-effort cleanup does not report as a failed step"


# ------------------------------------------------------------------------------------------------------------------ lifecycle

def test_up_after_down_brings_an_existing_clone_back(tmp_path, ready):
    """A clone made before (its env file exists) comes back with `up`, after host-up; without one `up` never starts devclone."""
    clone = steps.clone_env_file(tmp_path)
    clone.parent.mkdir(parents=True, exist_ok=True)
    clone.write_text("APP_ENV=it\n", encoding="utf-8")
    names = [s.name for s in steps.up_steps(ready, first_provisioning=False)]
    assert names[-2:] == ["host-up", "devclone-up"]
    devclone_up = {s.name: s for s in steps.up_steps(ready, first_provisioning=False)}["devclone-up"].argv
    assert devclone_up[:4] == ["docker", "compose", "-p", "memes-staging-it"]
    assert devclone_up[-6:] == ["--profile", "devclone", "up", "-d", "--wait", "devclone"]


def test_up_does_not_start_devclone_and_down_reset_remove_it(tmp_path, ready):
    assert all("devclone" not in s.argv for s in steps.up_steps(ready, first_provisioning=False))
    for volumes in (False, True):
        stack_down = [s for s in steps.down_steps(ready, volumes=volumes) if s.name == "stack-down"][0].argv
        assert stack_down[stack_down.index("--profile", stack_down.index("ops")) + 1] == "devclone"
    status = [s for s in steps.status_steps(ready) if s.name == "stack-status"][0].argv
    assert "devclone" in status
