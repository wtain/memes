"""deploy/prod/host/install-rules.sh: the only way a rule file of another application reaches prometheus-apps (#363). A file is checked before it
moves into place; a refused file, or a reload that fails, leaves the folder as it was. The tests with a fake docker need only bash; the
checks of the rules themselves run the pinned Prometheus image and skip without a docker daemon."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROD = Path(__file__).resolve().parents[2] / "deploy" / "prod"
SCRIPT = PROD / "host" / "install-rules.sh"


def _bash():
    path = shutil.which("bash")
    if not path:
        return None
    probe = subprocess.run([path, "-c", "exit 0"], capture_output=True)
    return path if probe.returncode == 0 else None


BASH = _bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

DOCKER_OK = bool(shutil.which("docker")) and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
needs_docker = pytest.mark.skipif(not DOCKER_OK, reason="needs docker and the pinned prometheus image")

# Stands in for docker. The checking Prometheus answers with $FAKE_API; the running prometheus-apps reloads successfully after a HUP
# unless FAKE_RELOAD_FAILS is set.
FAKE_DOCKER = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
case "$1" in
  run)  case "$*" in *" -d "*) echo checkid ;;
          *) [ -z "${FAKE_EDITS:-}" ] || echo "edited during the check" >> "$FAKE_EDITS"; exit "${FAKE_CHECK:-0}" ;; esac ;;
  ps)   [ -n "${FAKE_NO_APPS:-}" ] || echo appsid ;;
  exec) case "$*" in
          *"kill -HUP 1") [ -n "${FAKE_RELOAD_FAILS:-}" ] || echo x >> "$FAKE_LOG.reloads" ;;
          *api/v1/rules*) cat "$FAKE_API" ;;
          *metrics*) n=$(cat "$FAKE_LOG.reloads" 2>/dev/null | wc -l); ok=1
                     if [ -n "${FAKE_RELOAD_FAILS:-}" ] && grep -q 'kill -HUP 1' "$FAKE_LOG"; then ok=0; fi
                     if [ -n "${FAKE_NEW_TIME_BUT_FAILED:-}" ] && grep -q 'kill -HUP 1' "$FAKE_LOG"; then ok=0; n=$((n + 1)); fi
                     [ -z "${FAKE_TIME_STANDS:-}" ] || n=0
                     echo "prometheus_config_last_reload_success_timestamp_seconds $((100 + n))"
                     echo "prometheus_config_last_reload_successful $ok" ;;
        esac ;;
esac
"""


def api(*rules):
    return json.dumps({"status": "success", "data": {"groups": [{"name": "g", "rules": list(rules)}]}})


def alert(app="blog", severity="warning", name="BlogSlow"):
    labels = {k: v for k, v in (("app", app), ("severity", severity)) if v is not None}
    return {"type": "alerting", "name": name, "labels": labels}


def write(path, text, mode=0o644):
    path.write_text(text, encoding="utf-8", newline="\n")
    path.chmod(mode)
    return path


@pytest.fixture
def box(tmp_path):
    (tmp_path / "rules.d").mkdir()
    write(tmp_path / "docker", FAKE_DOCKER, 0o755)
    write(tmp_path / "api.json", api(alert()))
    return tmp_path


def run(box, *args, **extra):
    env = {**os.environ, "APPS_RULES_DIR": (box / "rules.d").as_posix(), "PYTHON": Path(sys.executable).as_posix(),
           "INSTALL_RULES_WAIT": "3", **extra}
    return subprocess.run([BASH, str(SCRIPT), *[str(a) for a in args]], capture_output=True, text=True, env=env, timeout=180)


def fake(box, **extra):
    return {"DOCKER": (box / "docker").as_posix(), "FAKE_LOG": (box / "docker.log").as_posix(),
            "FAKE_API": (box / "api.json").as_posix(), **extra}


def installed(box):
    return {p.name: p.read_text(encoding="utf-8") for p in (box / "rules.d").iterdir()}


def docker_log(box):
    return (box / "docker.log").read_text(encoding="utf-8")


def test_installs_under_the_app_name_and_reloads(box):
    out = run(box, "blog", write(box / "candidate", "groups: []\n"), **fake(box))
    assert out.returncode == 0, out.stderr
    assert installed(box) == {"blog.yml": "groups: []\n"}
    assert "exec appsid kill -HUP 1" in docker_log(box) and "reloaded" in out.stdout
    # `docker kill` would make Docker take the container for stopped by hand and never restart it after a crash
    assert not any(line.startswith("kill ") for line in docker_log(box).splitlines())
    assert "rm -f checkid" in docker_log(box)      # the checking Prometheus is not left behind


@pytest.mark.parametrize("app", ("Blog", "../etc", "a" * 32, ""))
def test_bad_application_name(box, app):
    out = run(box, app, write(box / "candidate", "groups: []\n"), **fake(box))
    assert out.returncode == 1 and "bad application name" in out.stderr and installed(box) == {}


def test_usage(box):
    assert run(box, "blog", **fake(box)).returncode == 2


def test_remove_of_nothing(box):
    out = run(box, "blog", "--remove", **fake(box))
    assert out.returncode == 1 and "no rules of 'blog'" in out.stderr


def test_remove(box):
    write(box / "rules.d" / "blog.yml", "old\n")
    out = run(box, "blog", "--remove", **fake(box))
    assert out.returncode == 0, out.stderr
    assert installed(box) == {} and "exec appsid kill -HUP 1" in docker_log(box)


@pytest.mark.parametrize("previous", (None, "old\n"))
def test_a_failed_reload_puts_the_folder_back(box, previous):
    if previous:
        write(box / "rules.d" / "blog.yml", previous)
    write(box / "rules.d" / "wiki.yml", "other\n")
    out = run(box, "blog", write(box / "candidate", "new\n"), **fake(box, FAKE_RELOAD_FAILS="1"))
    assert out.returncode == 1 and "did not reload" in out.stderr
    assert installed(box) == {"wiki.yml": "other\n", **({"blog.yml": previous} if previous else {})}
    assert docker_log(box).count("exec appsid kill -HUP 1") == 2


def test_prometheus_not_running(box):
    out = run(box, "blog", write(box / "candidate", "groups: []\n"), **fake(box, FAKE_NO_APPS="1"))
    assert out.returncode == 0, out.stderr
    assert "not running" in out.stdout and "blog.yml" in installed(box)


@pytest.mark.parametrize("rule,why", [
    (alert(app=None), "app"), (alert(app="wiki"), "app"), (alert(severity=None), "severity"), (alert(severity="page"), "severity"),
    (alert(name="Watchdog"), "Watchdog"),
])
def test_labels_are_checked(box, rule, why):
    write(box / "api.json", api(alert(), rule))
    out = run(box, "blog", write(box / "candidate", "x\n"), **fake(box))
    assert out.returncode == 1 and why in out.stderr, out.stderr
    assert installed(box) == {}


GOOD = """groups:
  - name: blog
    rules:
      - record: blog:up
        expr: up{job="apps", app="blog"}
      - alert: BlogDown
        expr: blog:up == 0
        labels: {app: blog, severity: critical}
        annotations: {summary: "down {{ $labels.instance }}"}
"""


@needs_docker
def test_a_good_file_passes_the_real_check(box):
    out = run(box, "blog", write(box / "candidate", GOOD), DOCKER="docker", INSTALL_RULES_WAIT="60")
    assert out.returncode == 0, out.stdout + out.stderr
    assert installed(box) == {"blog.yml": GOOD}


@needs_docker
@pytest.mark.parametrize("text,why", [
    ("groups: [ {name: x, rules: [ {alert: A, expr: 'up ==' } ] } ]\n", "the file does not load"),
    (GOOD.replace("app: blog, ", ""), "BlogDown: needs the label app: blog"),
    (GOOD.replace("app: blog,", "app: wiki,"), "BlogDown: needs the label app: blog"),
    (GOOD.replace(", severity: critical", ""), "BlogDown: needs the label severity"),
    (GOOD.replace("severity: critical", "severity: page"), "BlogDown: needs the label severity"),
    (GOOD.replace("alert: BlogDown", "alert: Watchdog"), "Watchdog is reserved"),
    ("groups: []\n", "the file holds no rules"),
], ids=["syntax", "no-app", "other-app", "no-severity", "bad-severity", "watchdog", "empty"])
def test_the_real_check_refuses_and_changes_nothing(box, text, why):
    write(box / "rules.d" / "blog.yml", "old\n")
    out = run(box, "blog", write(box / "candidate", text), DOCKER="docker", INSTALL_RULES_WAIT="60")
    assert out.returncode == 1 and why in out.stderr, out.stdout + out.stderr
    assert installed(box) == {"blog.yml": "old\n"}


def test_the_labels_of_every_group_are_checked(box):
    groups = [{"name": "a", "rules": [alert()]}, {"name": "b", "rules": [alert(app=None, name="Later")]}]
    write(box / "api.json", json.dumps({"status": "success", "data": {"groups": groups}}))
    out = run(box, "blog", write(box / "candidate", "x\n"), **fake(box))
    assert out.returncode == 1 and "Later: needs the label app" in out.stderr, out.stderr
    assert installed(box) == {}


@pytest.mark.parametrize("fault", ("FAKE_TIME_STANDS", "FAKE_NEW_TIME_BUT_FAILED"))
def test_a_reload_counts_only_when_it_is_new_and_successful(box, fault):
    out = run(box, "blog", write(box / "candidate", "new\n"), **fake(box, **{fault: "1"}))
    assert out.returncode == 1 and "did not reload" in out.stderr, out.stdout
    assert installed(box) == {}


def test_what_was_checked_is_what_is_installed(box):
    candidate = write(box / "candidate", "checked\n")
    out = run(box, "blog", candidate, **fake(box, FAKE_EDITS=candidate.as_posix()))
    assert out.returncode == 0, out.stderr
    assert "edited" in candidate.read_text() and installed(box) == {"blog.yml": "checked\n"}


@pytest.mark.skipif(os.name == "nt", reason="file modes")
def test_prometheus_can_read_the_installed_file(box):
    assert run(box, "blog", write(box / "candidate", "x\n", 0o600), **fake(box)).returncode == 0
    assert (box / "rules.d" / "blog.yml").stat().st_mode & 0o777 == 0o644


def test_the_checks_run_without_network_and_the_reload_finds_the_service_of_this_project(box):
    assert run(box, "blog", write(box / "candidate", "x\n"), **fake(box)).returncode == 0
    lines = docker_log(box).splitlines()
    runs = [line for line in lines if line.startswith("run ")]
    assert len(runs) == 2 and all("--network none" in line for line in runs), runs
    (ps,) = [line for line in lines if line.startswith("ps ")]
    assert "label=com.docker.compose.project=memes-obs" in ps and "label=com.docker.compose.service=prometheus-apps" in ps


def test_a_checker_that_never_answers_is_given_up(box):
    (box / "api.json").unlink()
    out = run(box, "blog", write(box / "candidate", "x\n"), **fake(box))
    assert out.returncode == 1 and "did not answer" in out.stderr, out.stderr
    assert installed(box) == {} and "rm -f checkid" in docker_log(box)


def test_a_missing_rule_file_is_named(box):
    out = run(box, "blog", box / "nothing", **fake(box))
    assert out.returncode == 1 and "not found" in out.stderr and not (box / "docker.log").exists()


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="needs a user that is not root")
def test_only_root_writes_the_real_folder(box):
    out = run(box, "blog", write(box / "candidate", "x\n"), **fake(box, APPS_RULES_DIR=""))
    assert out.returncode == 1 and "run as root" in out.stderr


@pytest.mark.skipif(not shutil.which("flock"), reason="needs flock")
def test_a_second_install_waits_its_turn(box):
    import fcntl
    held = os.open(box / "rules.d", os.O_RDONLY)
    try:
        fcntl.flock(held, fcntl.LOCK_EX)
        out = run(box, "blog", write(box / "candidate", "x\n"), **fake(box))
    finally:
        os.close(held)
    assert out.returncode == 1 and "another install-rules is running" in out.stderr and installed(box) == {}
