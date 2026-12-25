"""deploy/prod/host/install-site.sh: the only way a site file of another application reaches the edge Caddy. A file is validated together
with the installed ones before it moves into place; a refused or unloadable file leaves the folder as it was. The tests with a fake docker
need only bash; the validation tests run the pinned Caddy image and skip without a docker daemon."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROD = Path(__file__).resolve().parents[2] / "deploy" / "prod"
SCRIPT = PROD / "host" / "install-site.sh"


def _bash():
    path = shutil.which("bash")
    if not path:
        return None
    probe = subprocess.run([path, "-c", "exit 0"], capture_output=True)
    return path if probe.returncode == 0 else None


BASH = _bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

DOCKER_OK = bool(shutil.which("docker")) and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
needs_docker = pytest.mark.skipif(not DOCKER_OK, reason="needs docker and the pinned caddy image")

# Stands in for docker: validation and reload answer with the given exit codes, `ps` names a running edge unless FAKE_NO_EDGE is set.
FAKE_DOCKER = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
case "$1" in
  run)  echo '{}'; exit "${FAKE_VALIDATE:-0}" ;;
  ps)   if [ -n "${FAKE_RESTARTING:-}" ]; then case "$*" in *status=running*) ;; *) echo edgeid ;; esac
        elif [ -z "${FAKE_NO_EDGE:-}" ]; then echo edgeid; fi ;;
  exec) exit "${FAKE_RELOAD:-0}" ;;
esac
"""


@pytest.fixture
def box(tmp_path):
    sites = tmp_path / "sites.d"
    sites.mkdir()
    env_file = tmp_path / "edge.prod.env"
    env_file.write_text("ACME_EMAIL=ops@example.test\nMETAL_HOST=http://:8080\nGENERAL_HOST=http://:8081\nIT_HOST=http://:8082\n",
                        encoding="utf-8", newline="\n")
    return tmp_path


def fake(box, **extra):
    script = box / "docker"
    script.write_text(FAKE_DOCKER, encoding="utf-8", newline="\n")
    script.chmod(0o755)
    return {"DOCKER": script.as_posix(), "FAKE_LOG": (box / "docker.log").as_posix(), **extra}


def site(box, text, name="candidate.caddy"):
    path = box / name
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def run(box, *args, **extra):
    env = {**os.environ, "EDGE_SITES_DIR": (box / "sites.d").as_posix(), "EDGE_ENV_FILE": (box / "edge.prod.env").as_posix(),
           "PYTHON": Path(sys.executable).as_posix(), **extra}
    return subprocess.run([BASH, str(SCRIPT), *[str(a) for a in args]], capture_output=True, text=True, env=env, timeout=120)


def installed(box):
    return {p.name: p.read_text(encoding="utf-8") for p in (box / "sites.d").iterdir()}


SITE = 'http://:8090 {\n\trespond "one"\n}\n'
OTHER = 'http://:8091 {\n\trespond "two"\n}\n'


def test_installs_the_file_under_the_app_name_and_reloads(box):
    out = run(box, "blog", site(box, SITE), **fake(box))
    assert out.returncode == 0, out.stderr
    assert installed(box) == {"blog.caddy": SITE}
    assert "exec edgeid caddy reload --config /etc/caddy/Caddyfile" in (box / "docker.log").read_text()


def test_a_second_app_leaves_the_first_one_alone(box):
    env = fake(box)
    assert run(box, "blog", site(box, SITE), **env).returncode == 0
    assert run(box, "wiki", site(box, OTHER), **env).returncode == 0
    assert installed(box) == {"blog.caddy": SITE, "wiki.caddy": OTHER}


@pytest.mark.parametrize("name", ["", "../x", "a/b", "Blog", "-x", "a.b", "x" * 32])
def test_refuses_a_bad_app_name_before_anything_is_touched(box, name):
    out = run(box, name, site(box, SITE), **fake(box))
    assert out.returncode != 0
    assert installed(box) == {}
    assert not (box / "docker.log").exists()


def test_refused_validation_leaves_the_folder_unchanged(box):
    out = run(box, "blog", site(box, SITE), **fake(box, FAKE_VALIDATE="1"))
    assert out.returncode != 0
    assert installed(box) == {}


@pytest.mark.parametrize("before", [{}, {"blog.caddy": OTHER}])
def test_a_failed_reload_restores_what_was_there(box, before):
    for name, text in before.items():
        site(box / "sites.d", text, name)
    out = run(box, "blog", site(box, SITE), **fake(box, FAKE_RELOAD="1"))
    assert out.returncode != 0
    assert installed(box) == before


def test_installs_without_a_running_edge_and_says_so(box):
    out = run(box, "blog", site(box, SITE), **fake(box, FAKE_NO_EDGE="1"))
    assert out.returncode == 0, out.stderr
    assert installed(box) == {"blog.caddy": SITE}
    assert "not running" in out.stdout


def test_remove_takes_the_site_out(box):
    env = fake(box)
    assert run(box, "blog", site(box, SITE), **env).returncode == 0
    assert run(box, "wiki", site(box, OTHER), **env).returncode == 0
    out = run(box, "blog", "--remove", **env)
    assert out.returncode == 0, out.stderr
    assert installed(box) == {"wiki.caddy": OTHER}
    assert run(box, "blog", "--remove", **env).returncode != 0, "nothing to remove is an error, a typo must not look like success"


def test_a_failed_reload_of_a_removal_puts_the_site_back(box):
    site(box / "sites.d", SITE, "blog.caddy")
    out = run(box, "blog", "--remove", **fake(box, FAKE_RELOAD="1"))
    assert out.returncode != 0
    assert installed(box) == {"blog.caddy": SITE}


def test_a_crash_looping_edge_does_not_get_the_bad_file_put_back(box):
    site(box / "sites.d", SITE, "bad.caddy")
    out = run(box, "bad", "--remove", **fake(box, FAKE_RESTARTING="1", FAKE_RELOAD="1"))
    assert out.returncode == 0, out.stderr
    assert installed(box) == {}
    assert "not running" in out.stdout


@pytest.mark.skipif(shutil.which("flock") is None, reason="needs flock (Linux)")
def test_a_second_install_at_the_same_time_is_refused(box):
    import fcntl
    held = os.open(box / "sites.d", os.O_RDONLY)
    try:
        fcntl.flock(held, fcntl.LOCK_EX)
        out = run(box, "blog", site(box, SITE), **fake(box))
    finally:
        os.close(held)
    assert out.returncode != 0 and "another install-site" in out.stderr, out.stderr
    assert installed(box) == {}


def test_script_has_lf_endings_only():
    assert b"\r" not in SCRIPT.read_bytes()


@needs_docker
def test_the_pinned_caddy_accepts_a_good_site(box):
    out = run(box, "blog", site(box, SITE), FAKE_NO_EDGE="1")
    assert out.returncode == 0, out.stderr
    assert installed(box) == {"blog.caddy": SITE}


@needs_docker
@pytest.mark.parametrize("text", [
    "http://:8090 {\n\tnot_a_directive\n}\n",
    'http://:8082 {\n\trespond "takes the place of it"\n}\n',     # the IT_HOST of the test env file
    "{\n\temail someone@example.test\n}\n",                       # a global options block
], ids=["syntax", "memes-hostname", "global-options"])
def test_the_pinned_caddy_refuses_a_bad_site_and_nothing_changes(box, text):
    site(box / "sites.d", OTHER, "wiki.caddy")
    out = run(box, "blog", site(box, text))
    assert out.returncode != 0
    assert "refused" in out.stderr, out.stderr
    assert installed(box) == {"wiki.caddy": OTHER}


def test_the_image_is_read_from_the_edge_compose_file():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "compose.yaml" in text
    assert not re.search(r"caddy:\d", text), "a second pinned image would drift from the one that serves"


def real_hostnames(box):
    """The edge of a real host: hostnames, not the bare ports of the other tests (a bare port has no host matcher)."""
    site(box, "ACME_EMAIL=ops@example.test\nMETAL_HOST=metal.example.test\nGENERAL_HOST=general.example.test\n"
              "IT_HOST=it.example.test\n", "edge.prod.env")
    return box


@needs_docker
@pytest.mark.parametrize("address", [
    "it.example.test/api/*", "http://it.example.test", "it.example.test:443", "IT.Example.Test", "*.example.test",
    "blog.example.test, http://metal.example.test",
])
def test_no_form_of_a_memes_hostname_is_accepted(box, address):
    real_hostnames(box)
    out = run(box, "blog", site(box, address + ' {\n\trespond "mine"\n}\n'))
    assert out.returncode != 0
    assert "refused" in out.stderr, out.stderr
    assert installed(box) == {}


@needs_docker
def test_another_apps_hostname_is_protected_and_the_own_one_can_be_replaced(box):
    real_hostnames(box)
    first = site(box, 'blog.example.test {\n\timport quiet_log\n\treverse_proxy blog-web:8000\n}\n')
    assert run(box, "blog", first).returncode == 0
    assert run(box, "blog", first).returncode == 0, "replacing the own file is not a clash with itself"
    out = run(box, "wiki", site(box, 'blog.example.test/x/* {\n\trespond "mine"\n}\n'))
    assert out.returncode != 0 and "blog.example.test" in out.stderr, out.stderr


@needs_docker
def test_validation_runs_under_the_limits_of_the_running_edge(box):
    real_hostnames(box)
    text = 'blog.example.test {\n\tlog {\n\t\toutput file /srv/blog/access.log\n\t}\n\trespond "x"\n}\n'
    out = run(box, "blog", site(box, text))
    assert out.returncode != 0 and "refused" in out.stderr, out.stderr
    assert installed(box) == {}
