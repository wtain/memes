"""deploy/prod/backup.sh pings its heartbeat URL: the URL after a good run, URL/fail after a bad one (shared alerting, #363).
`DOCKER` and `CURL` point at fakes; nothing leaves the machine."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "prod" / "backup.sh"
URL = "https://hb.example/abc"


def _bash():
    path = shutil.which("bash")
    if not path:
        return None
    probe = subprocess.run([path, "-c", "command -v awk sha256sum install"], capture_output=True)
    return path if probe.returncode == 0 else None


BASH = _bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

FAKE_DOCKER = """#!/usr/bin/env bash
case "$*" in
  ps*) echo dbid ;;
  *"current_database()"*) echo "memes_it it" ;;
  *"show server_version"*) echo 18.0 ;;
  *pg_dump*) [ -z "${FAKE_KILLED:-}" ] || { kill -"$FAKE_KILLED" "$PPID"; echo PGDMP; exit 0; }
             [ -z "${FAKE_DUMP_FAILS:-}" ] || exit 1; echo PGDMP ;;
  *"pg_restore --list"*) echo "1; 0 1 TABLE DATA public users owner" ;;
  *pg_restore*) printf 'COPY public.users (id) FROM stdin;\\n1\\n\\\\.\\n' ;;
esac
"""

FAKE_CURL = """#!/usr/bin/env bash
echo "$*" >> "$CURL_ARGS"
cat >> "$CURL_STDIN"
exit "${CURL_EXIT:-0}"
"""


def write(path, text, mode=0o644):
    path.write_text(text, encoding="utf-8", newline="\n")
    path.chmod(mode)
    return path


@pytest.fixture
def box(tmp_path):
    (tmp_path / "srv" / "it" / "backups").mkdir(parents=True)
    write(tmp_path / "backup.env", "PGPASSWORD=x\n", 0o600)
    write(tmp_path / "tables", "users\n")
    write(tmp_path / "docker", FAKE_DOCKER, 0o755)
    write(tmp_path / "curl", FAKE_CURL, 0o755)
    return tmp_path


def run(box, url=URL, **extra):
    if url is not None:
        write(box / "url", url + "\n", 0o600)
    env = {**os.environ,
           "MEMES_ROOT": (box / "srv").as_posix(), "MEMES_VARLIB": (box / "var").as_posix(),
           "BACKUP_ENV_FILE": (box / "backup.env").as_posix(), "BACKUP_TABLES": (box / "tables").as_posix(),
           "BACKUP_HEARTBEAT_URL_FILE": (box / "url").as_posix(),
           "DOCKER": (box / "docker").as_posix(), "CURL": (box / "curl").as_posix(),
           "CURL_ARGS": (box / "args").as_posix(), "CURL_STDIN": (box / "stdin").as_posix(),
           "PYTHON": Path(sys.executable).as_posix(), **extra}
    return subprocess.run([BASH, str(SCRIPT), "it"], capture_output=True, text=True, env=env, timeout=120)


def pings(box):
    stdin = box / "stdin"
    return stdin.read_text(encoding="utf-8").splitlines() if stdin.exists() else []


def test_success_pings_the_url(box):
    out = run(box)
    assert out.returncode == 0, out.stderr
    assert pings(box) == [f'url = "{URL}"']


def test_failed_dump_pings_fail(box):
    out = run(box, FAKE_DUMP_FAILS="1")
    assert out.returncode != 0
    assert pings(box) == [f'url = "{URL}/fail"']


@pytest.mark.parametrize("signal", ("TERM", "INT"))
def test_a_killed_backup_pings_fail(box, signal):
    # systemd stops a backup that hangs (TimeoutStartSec) with SIGTERM: that is no success
    out = run(box, FAKE_KILLED=signal)
    assert out.returncode != 0, out.stdout
    assert pings(box) == [f'url = "{URL}/fail"']


def test_missing_env_file_pings_fail(box):
    (box / "backup.env").unlink()
    out = run(box)
    assert out.returncode != 0 and "backup.env not found" in out.stderr
    assert pings(box) == [f'url = "{URL}/fail"']


def test_url_is_never_an_argument_or_output(box):
    out = run(box)
    assert "hb.example" not in (box / "args").read_text() + out.stdout + out.stderr


def test_trailing_slash(box):
    run(box, url=URL + "/", FAKE_DUMP_FAILS="1")
    assert pings(box) == [f'url = "{URL}/fail"']


def test_no_url_file(box):
    out = run(box, url=None)
    assert out.returncode == 0, out.stderr
    assert "no heartbeat" in out.stdout and pings(box) == []


def test_failing_ping_does_not_fail_the_backup(box):
    out = run(box, CURL_EXIT="22")
    assert out.returncode == 0, out.stderr
    assert "heartbeat ping failed" in out.stderr


@pytest.mark.parametrize("url", ("https://hb.example/a b", 'https://hb.example/a"b', "ftp://hb.example/abc", ""))
def test_malformed_url_is_not_used_and_not_fatal(box, url):
    out = run(box, url=url)
    assert out.returncode == 0, out.stderr
    assert pings(box) == [] and "no heartbeat" in out.stdout and "hb.example" not in out.stdout + out.stderr


def test_a_held_lock_is_left_to_its_owner(box):
    lock = box / "var" / "it" / ".backup.lock"
    lock.mkdir(parents=True)
    # a pid that certainly runs for the length of the test: the bash that starts the script
    holder = subprocess.Popen([BASH, "-c", f"echo $$ > '{(lock / 'pid').as_posix()}'; sleep 30"])
    try:
        for _ in range(100):
            if (lock / "pid").exists() and (lock / "pid").read_text().strip():
                break
            __import__("time").sleep(0.1)
        out = run(box)
        assert out.returncode != 0 and "another backup is running" in out.stderr
        assert (lock / "pid").exists()
    finally:
        holder.kill()


def test_curl_fails_on_an_http_error_and_gives_up_in_time(box):
    run(box)
    args = (box / "args").read_text().split()
    assert "-fsS" in args and args[args.index("-m") + 1] == "10" and args[args.index("--retry") + 1] == "3"


def test_the_url_file_of_the_environment_is_the_default(box):
    out = run(box, url=None, BACKUP_HEARTBEAT_URL_FILE="")
    assert "no heartbeat: /etc/memes/it/backup.heartbeat-url" in out.stdout


def test_a_url_file_with_windows_line_ends(box):
    (box / "url").write_bytes((URL + "\r\n").encode())
    run(box, url=None)
    assert pings(box) == [f'url = "{URL}"']


def test_a_failed_run_leaves_nothing_behind(box):
    # the last rename of the dump fails: the set is half published
    tools = box / "tools"
    tools.mkdir()
    write(tools / "mv", '#!/bin/sh\ncase "$*" in *.dump.part*) exit 1 ;; esac\nfor p in /bin/mv /usr/bin/mv; do [ -x $p ] && exec $p "$@"; done\n', 0o755)
    out = run(box, PATH=f"{tools}{os.pathsep}{os.environ['PATH']}")
    assert out.returncode != 0, out.stdout
    assert not list((box / "srv" / "it" / "backups").glob("*.part"))
    assert not list((box / "var" / "it").iterdir())      # neither the work folder nor the lock
