"""deploy/prod/host/release.sh: one environment released by one command (spec 2026-12-28-automated-prod-deploy-design.md,
stage 1). A fake docker records every call, keeps the revision marker in a file and fails on request; only bash is needed."""
import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "prod" / "host" / "release.sh"
OLD, NEW = "a" * 40, "b" * 40
SECRET = "s3cr3t-do-not-print"


def _bash():
    path = shutil.which("bash")
    if not path:
        return None
    probe = subprocess.run([path, "-c", "echo $BASH_VERSION"], capture_output=True, text=True)
    return path if probe.returncode == 0 and probe.stdout.strip() else None


BASH = _bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

# Every call is logged as "<BACKEND_TAG in the shell or -> :: <args>". `up` fails when the env file holds FAKE_UP_FAILS_TAG.
FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "${BACKEND_TAG:--} :: $*" >> "$FAKE_LOG"
args="$*"
cat >> "$FAKE_LOG.stdin"   # a compose client may read its stdin
case "$args" in
  "image inspect "*) [ -n "${FAKE_MISSING_IMAGE:-}" ] && [[ "$args" == *":$FAKE_MISSING_IMAGE" ]] && exit 1
    exit "${FAKE_IMAGE:-0}" ;;
  *" config -q") exit "${FAKE_CONFIG:-0}" ;;
  *" migrate pending") exit "${FAKE_PENDING:-0}" ;;
  *" -T migrate") exit "${FAKE_MIGRATE:-0}" ;;
  *" up -d "*)
    env_file=""; prev=""
    for a in "$@"; do [ "$prev" = "--env-file" ] && env_file=$a; prev=$a; done
    tag=$(sed -n 's/^BACKEND_TAG=//p' "$env_file")
    echo "compose says: starting $tag"
    if [ -n "${FAKE_PAUSE:-}" ] && [ ! -e "$FAKE_PAUSE.reached" ]; then
      : > "$FAKE_PAUSE.reached"; while [ ! -e "$FAKE_PAUSE.go" ]; do sleep 0.1; done
    fi
    if [ -n "${FAKE_SIGNAL:-}" ] && [ "$tag" != "${FAKE_OLD:-}" ]; then kill -s "$FAKE_SIGNAL" "$PPID"; fi
    if [ -n "${FAKE_DISK_FULL:-}" ]; then : > "$FAKE_DISK_FULL"; fi
    case " ${FAKE_UP_FAILS_TAG:-} " in *" $tag "*) exit 1 ;; esac ;;
  *"ALTER DATABASE"*RESET*) : > "$FAKE_MARKER" ;;
  *"ALTER DATABASE"*)
    value=${args##*"memes.revision = '"}; value=${value%"'"*}
    [ "$value" = "${FAKE_ALTER_FAILS:-none}" ] && exit 1
    echo "$value" > "$FAKE_MARKER" ;;
  *"current_setting('memes.revision'"*) [ -n "${FAKE_NO_DB:-}" ] && exit 1; cat "$FAKE_MARKER" ;;
esac
exit 0
"""


class Box:
    def __init__(self, root: Path):
        self.root = root
        self.deploy = root / "deploy"
        (self.deploy / "env").mkdir(parents=True)
        (self.deploy / "compose.yaml").write_bytes(b"services: {}\n")
        self.env_file = self.deploy / "env" / "it.prod.env"
        self.env_file.write_bytes(f"MEMES_ENV=it\nBACKEND_TAG={OLD}\nPOSTGRES_PASSWORD={SECRET}\n".encode())
        self.marker = root / "marker"
        self.marker.write_bytes(f"{OLD}\n".encode())
        self.log = root / "docker.log"
        self.log.write_bytes(b"")
        (root / "docker").write_bytes(FAKE_DOCKER.encode())
        (root / "backup").write_bytes(b'#!/usr/bin/env bash\necho "backup $*" >> "$FAKE_LOG"\nexit "${FAKE_BACKUP:-0}"\n')
        for name in ("docker", "backup"):
            (root / name).chmod(0o755)

    def environ(self, **extra):
        env = {k: v for k, v in os.environ.items() if k != "BACKEND_TAG"}
        env.update({"MEMES_DEPLOY_DIR": self.deploy.as_posix(), "MEMES_VARLIB": (self.root / "varlib").as_posix(),
                    "DOCKER": (self.root / "docker").as_posix(), "BACKUP": (self.root / "backup").as_posix(),
                    "FAKE_LOG": self.log.as_posix(), "FAKE_MARKER": self.marker.as_posix(), "FAKE_OLD": OLD, **extra})
        return env

    def run(self, *args, stdin="", **extra):
        out = subprocess.run([BASH, str(SCRIPT), *args], input=stdin, capture_output=True, text=True,
                             env=self.environ(**extra), timeout=120)
        assert SECRET not in out.stdout + out.stderr
        return out

    def tag(self):
        return next(ln.split("=", 1)[1] for ln in self.env_file.read_text().splitlines() if ln.startswith("BACKEND_TAG="))

    def revision(self):
        return self.marker.read_text().strip()

    def calls(self):
        return self.log.read_text().splitlines()

    def position(self, fragment):
        return next(i for i, line in enumerate(self.calls()) if fragment in line)

    def untouched(self):
        return self.tag() == OLD and self.revision() == OLD and not any(" up -d " in c for c in self.calls())


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_a_release_runs_the_steps_in_order_and_records_the_commit(box):
    out = box.run("release", "it", NEW)
    assert out.returncode == 0, out.stderr
    assert box.tag() == NEW and box.revision() == NEW
    steps = [f"image inspect memes-backend:{NEW}", f"image inspect memes-migrate:{NEW}", "config -q", "migrate pending",
             "up -d", f"memes.revision = '{NEW}'"]
    positions = [box.position(s) for s in steps]
    assert positions == sorted(positions)
    migrate = next(c for c in box.calls() if c.endswith("-T migrate"))
    assert migrate.startswith(f"{NEW} :: ")   # the new image migrates while the env file still names the old one
    assert "-p memes-it" in migrate and "--profile ops" in migrate
    assert box.position("migrate pending") < box.calls().index(migrate) < box.position("up -d")
    assert not any(c.startswith("backup") for c in box.calls())


def test_the_rest_of_the_env_file_is_kept(box):
    before = box.env_file.read_text().replace(OLD, NEW)
    assert box.run("release", "it", NEW).returncode == 0
    assert box.env_file.read_text() == before


def test_releasing_the_same_commit_twice_is_harmless(box):
    assert box.run("release", "it", NEW).returncode == 0
    assert box.run("release", "it", NEW).returncode == 0
    assert box.tag() == NEW and box.revision() == NEW


def test_status_names_the_tag_and_the_revision_and_changes_nothing(box):
    out = box.run("status", "it")
    assert out.returncode == 0, out.stderr
    assert f"tag={OLD}" in out.stdout and f"revision={OLD}" in out.stdout
    assert box.untouched()


@pytest.mark.parametrize("args", [(), ("release",), ("release", "prod", NEW), ("release", "it"), ("release", "it", "abc123"),
                                  ("release", "it", NEW, "--force"), ("release", "it", NEW, "--compose-sha256"),
                                  ("status", "it", "x"), ("release", "../it", NEW)])
def test_bad_arguments_are_refused_before_docker_is_called(box, args):
    assert box.run(*args).returncode == 2
    assert box.calls() == []


@pytest.mark.parametrize("fake", [{"FAKE_IMAGE": "1"}, {"FAKE_CONFIG": "1"}, {"FAKE_PENDING": "2"}])
def test_a_refusal_changes_nothing(box, fake):
    assert box.run("release", "it", NEW, **fake).returncode == 2
    assert box.untouched()
    assert not any(c.endswith("-T migrate") for c in box.calls())


@pytest.mark.parametrize("fake", [{"FAKE_NO_DB": "1"}, {"FAKE_PENDING": "1"}, {"FAKE_MIGRATE": "3"}])
def test_a_failure_before_the_restart_leaves_the_backend_alone(box, fake):
    out = box.run("release", "it", NEW, **fake)
    assert out.returncode == 1, out.stderr
    assert box.untouched()


def test_migrations_need_the_flag(box):
    out = box.run("release", "it", NEW, FAKE_PENDING="4")
    assert out.returncode == 2
    assert "--allow-migrations" in out.stderr
    assert box.untouched()
    assert not any(c.endswith("-T migrate") or c.startswith("backup") for c in box.calls())


def test_allowed_migrations_are_backed_up_first(box):
    out = box.run("release", "it", NEW, "--allow-migrations", FAKE_PENDING="4")
    assert out.returncode == 0, out.stderr
    backup = box.calls().index("backup it")
    assert backup < next(i for i, c in enumerate(box.calls()) if c.endswith("-T migrate"))


def test_a_failed_backup_stops_before_the_migration(box):
    assert box.run("release", "it", NEW, "--allow-migrations", FAKE_PENDING="4", FAKE_BACKUP="1").returncode == 1
    assert box.untouched()
    assert not any(c.endswith("-T migrate") for c in box.calls())


def test_the_compose_file_hash_ignores_line_endings_and_refuses_a_difference(box):
    good = hashlib.sha256(b"services: {}\n").hexdigest()
    box.deploy.joinpath("compose.yaml").write_bytes(b"services: {}\r\n")
    assert box.run("release", "it", NEW, "--compose-sha256", "0" * 64).returncode == 2
    assert box.untouched()
    assert box.run("release", "it", NEW, "--compose-sha256", good).returncode == 0


@pytest.mark.parametrize("fake", [{"FAKE_UP_FAILS_TAG": NEW}, {"FAKE_ALTER_FAILS": NEW}])
def test_a_failure_after_the_restart_goes_back_to_the_previous_release(box, fake):
    out = box.run("release", "it", NEW, **fake)
    assert out.returncode == 3, out.stderr
    assert box.tag() == OLD and box.revision() == OLD
    assert sum(" up -d " in c for c in box.calls()) == 2


def test_a_failed_rollback_is_loud_and_distinct(box):
    out = box.run("release", "it", NEW, FAKE_UP_FAILS_TAG=f"{NEW} {OLD}")
    assert out.returncode == 5
    assert "ROLLBACK FAILED" in out.stderr
    assert box.tag() == OLD


def test_a_first_release_that_fails_has_nothing_to_go_back_to(box):
    box.env_file.write_bytes(b"MEMES_ENV=it\n")
    box.marker.write_bytes(b"")
    out = box.run("release", "it", NEW, FAKE_UP_FAILS_TAG=NEW)
    assert out.returncode == 5
    assert "no previous release" in out.stderr


@pytest.mark.skipif(subprocess.run([BASH or "false", "-c", "command -v flock"], capture_output=True).returncode != 0,
                    reason="flock not available (the VPS has it)")
def test_a_second_release_at_the_same_time_is_refused(box):
    lock = box.root / "varlib" / "it" / "release.lock"
    lock.parent.mkdir(parents=True)
    holder = subprocess.Popen([BASH, "-c", f"exec 9>'{lock.as_posix()}'; flock 9; echo held; sleep 60"],
                              stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        out = box.run("release", "it", NEW)
        assert out.returncode == 2 and "another release" in out.stderr
        assert box.untouched()
    finally:
        holder.kill()
        holder.wait()


# ------------------------------------------------------------------------------------- the database is never recreated

def test_a_release_never_starts_or_recreates_the_database(box):
    assert box.run("release", "it", NEW).returncode == 0
    acting = [c for c in box.calls() if " run --rm " in c or " up -d " in c]
    assert len(acting) == 3 and all("--no-deps" in c for c in acting), acting


def test_the_callers_stdin_is_left_alone(box):
    assert box.run("release", "it", NEW, stdin="metal\ngeneral\n").returncode == 0
    assert Path(str(box.log) + ".stdin").read_text() == ""


# ------------------------------------------------------------------------------------- the terminal or session goes away

def _run_and_hang_up(box, **extra):
    """Starts a release, closes its output while the new backend is starting, and returns the exit code."""
    pause = (box.root / "pause").as_posix()
    proc = subprocess.Popen([BASH, str(SCRIPT), "release", "it", NEW], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=box.environ(FAKE_PAUSE=pause, **extra))
    deadline = time.monotonic() + 60
    while not Path(pause + ".reached").exists():
        assert proc.poll() is None and time.monotonic() < deadline, "the release never reached the restart"
        time.sleep(0.05)
    proc.stdout.close()
    proc.stderr.close()
    Path(pause + ".go").write_bytes(b"")
    return proc.wait(timeout=60)


def test_a_closed_output_does_not_stop_the_rollback(box):
    assert _run_and_hang_up(box, FAKE_UP_FAILS_TAG=NEW) == 3
    assert box.tag() == OLD and box.revision() == OLD


def test_a_closed_output_does_not_turn_a_good_release_into_a_failure(box):
    assert _run_and_hang_up(box) == 0
    assert box.tag() == NEW and box.revision() == NEW


def test_a_hangup_during_the_switch_does_not_interrupt_it(box):
    assert box.run("release", "it", NEW, FAKE_SIGNAL="HUP").returncode == 0
    assert box.tag() == NEW and box.revision() == NEW


def test_a_termination_during_the_switch_goes_back(box):
    assert box.run("release", "it", NEW, FAKE_SIGNAL="TERM").returncode == 3
    assert box.tag() == OLD and box.revision() == OLD


def test_the_compose_output_of_the_switch_is_kept_and_shown(box):
    out = box.run("release", "it", NEW)
    assert f"compose says: starting {NEW}" in out.stdout
    assert f"compose says: starting {NEW}" in (box.root / "varlib" / "it" / "release.log").read_text()


def test_a_rollback_that_cannot_rewrite_the_env_file_says_so(box):
    shim = box.root / "shim"
    shim.mkdir()
    full = (box.root / "disk-full").as_posix()
    (shim / "cp").write_bytes(f'#!/usr/bin/env bash\n[ -e "{full}" ] && exit 1\nexec /bin/cp "$@"\n'.encode())
    (shim / "cp").chmod(0o755)
    out = box.run("release", "it", NEW, FAKE_UP_FAILS_TAG=NEW, FAKE_DISK_FULL=full,
                  PATH=str(shim) + os.pathsep + os.environ["PATH"])
    assert out.returncode == 5, out.stderr
    assert "ROLLBACK FAILED" in out.stderr


# ------------------------------------------------------------------------------------- what to go back to

def test_the_marker_names_the_way_back_when_the_env_file_is_ahead_of_it(box):
    box.env_file.write_bytes(box.env_file.read_bytes().replace(OLD.encode(), NEW.encode()))
    out = box.run("release", "it", NEW, FAKE_UP_FAILS_TAG=NEW)
    assert out.returncode == 3, out.stderr
    assert box.tag() == OLD and box.revision() == OLD


def test_a_failed_first_release_does_not_go_back_to_itself(box):
    box.marker.write_bytes(b"")
    box.env_file.write_bytes(box.env_file.read_bytes().replace(OLD.encode(), NEW.encode()))
    out = box.run("release", "it", NEW, FAKE_UP_FAILS_TAG=NEW)
    assert out.returncode == 5 and "no previous release" in out.stderr
    assert sum(" up -d " in c for c in box.calls()) == 1


def test_a_previous_image_that_is_gone_is_announced_and_not_started(box):
    out = box.run("release", "it", NEW, FAKE_UP_FAILS_TAG=NEW, FAKE_MISSING_IMAGE=OLD)
    assert out.returncode == 5 and "no previous release" in out.stderr
    assert "WARNING" in out.stdout
    assert sum(" up -d " in c for c in box.calls()) == 1


def test_no_rollback_stops_the_backend_instead_of_starting_the_old_one(box):
    out = box.run("release", "it", NEW, "--no-rollback", FAKE_UP_FAILS_TAG=NEW)
    assert out.returncode == 5, out.stderr
    assert sum(" up -d " in c for c in box.calls()) == 1
    assert any(c.endswith("stop backend metrics") for c in box.calls())


def test_an_env_file_without_a_tag_line_or_final_newline_is_not_glued(box):
    box.env_file.write_bytes(b"MEMES_ENV=it\nLAST=value")
    box.marker.write_bytes(b"")
    assert box.run("release", "it", NEW).returncode == 0
    assert box.env_file.read_text().splitlines() == ["MEMES_ENV=it", "LAST=value", f"BACKEND_TAG={NEW}"]
