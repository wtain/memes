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
  run)  case "$*" in *" -d "*) echo checkid ;; *) exit "${FAKE_CHECK:-0}" ;; esac ;;
  ps)   [ -n "${FAKE_NO_APPS:-}" ] || echo appsid ;;
  exec) case "$*" in
          *"kill -HUP 1") [ -n "${FAKE_RELOAD_FAILS:-}" ] || echo x >> "$FAKE_LOG.reloads" ;;
          *api/v1/rules*) cat "$FAKE_API" ;;
          *metrics*) n=$(cat "$FAKE_LOG.reloads" 2>/dev/null | wc -l); ok=1
                     if [ -n "${FAKE_RELOAD_FAILS:-}" ] && grep -q 'kill -HUP 1' "$FAKE_LOG"; then ok=0; fi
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
