"""The staging ssh host (A0, deploy/staging/host): the image built from its Dockerfile, started the way compose.staging.yaml starts it
(same mounts, with tmp_path directories in place of deploy/staging/state/), with the three keys `python -m tools.staging init` really
generates. host_container_checks.sh then checks, from inside the container, that the REAL setup-host.sh, sshd drop-in and gate apply:
the tunnel key forwards only to 127.0.0.1:6436 (relayed by socat to `db:5432`, here a fake Postgres on the container loopback), the
verb key reaches only the gate (pull-list sees the bug-reports mount, `pull-list inbox`/`delete-verified inbox` the contributions inbox), the upload key lands in the chroot, password login is refused.

Needs a Docker daemon and the pinned base image locally (skipped otherwise); the build needs apt (network). Throwaway containers
`staging-t3-*` and `staging-e4-*` (the gate's free-space floor), removed afterwards; the image `memes-staging-host:t3test` is kept as a build cache. Nothing is published beyond the
loopback (a random port chosen by docker)."""
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

from tools import staging
from tools import staging_steps as steps

pytestmark = pytest.mark.docker

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
HOST_DIR = ROOT / "deploy" / "staging" / "host"
BASE_IMAGE = "debian@sha256:a72b4433de1cf7d6bae0c4cee74d0547f58601a643b3375f070c51600d63b6b2"
IMAGE = "memes-staging-host:t3test"
BUG_NAME = "20261203T000000Z_00000000-0000-0000-0000-000000000001.json"
INBOX_NAME = "00000000-0000-4000-8000-000000000001.jpg"  # auth A6: a contributor upload, `<contribution id>.<ext>`


def _run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=kw.pop("timeout", 300), **kw)


def _docker_ready():
    return shutil.which("docker") is not None and _run(["docker", "version", "--format", "{{.Server.Version}}"]).returncode == 0


def _start(name, state, env=None):
    """docker run with the mounts of the compose service `host` (paths from `state`, laid out like deploy/staging/state/)."""
    keys = state / "keys"
    args = ["docker", "run", "-d", "--name", name, "--add-host", "db:127.0.0.1", "-p", "127.0.0.1::22",
            "-v", f"{(state / 'files').as_posix()}:/srv/memes/it/files",
            "-v", f"{(state / 'bug-reports').as_posix()}:/srv/memes/it/bug-reports",
            "-v", f"{(state / 'contributions-inbox').as_posix()}:/srv/memes/it/contributions-inbox",
            "-v", f"{(state / 'host-keys').as_posix()}:/var/lib/staging-host/hostkeys",
            "-v", f"{(ROOT / 'deploy' / 'prod').as_posix()}:/opt/deploy/prod:ro"]
    for k in steps.KEY_NAMES:
        args += ["-v", f"{(keys / (k + '.pub')).as_posix()}:/run/staging-keys/{k}.pub:ro"]
    for key, value in (env or {}).items():
        args += ["-e", f"{key}={value}"]
    started = _run(args + [IMAGE])
    assert started.returncode == 0, started.stderr
    for _ in range(120):
        logs = _run(["docker", "logs", name])
        text = logs.stdout + logs.stderr
        if "Server listening on" in text:
            return text
        if _run(["docker", "inspect", "-f", "{{.State.Running}}", name]).stdout.strip() != "true":
            pytest.fail("host container stopped:\n" + text[-3000:])
        time.sleep(0.5)
    pytest.fail("sshd did not start:\n" + text[-3000:])


def _exec(name, *cmd, **kw):
    return _run(["docker", "exec", name, *cmd], **kw)


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    if not _docker_ready():
        pytest.skip("no Docker daemon")
    if _run(["docker", "image", "inspect", BASE_IMAGE]).returncode != 0:
        pytest.skip(f"base image {BASE_IMAGE} not present locally")
    built = _run(["docker", "build", "-t", IMAGE, HOST_DIR.as_posix()], timeout=900)
    assert built.returncode == 0, built.stderr[-3000:]

    root = tmp_path_factory.mktemp("staging-root")
    # the real init: env file and the three keypairs (ssh-keygen through the same runner `init` uses)
    code = staging.main(["init"], root=root, port_in_use=lambda port, host="127.0.0.1": False, is_tracked=lambda path: False)
    assert code == 0
    state = steps.state_dir(root)
    for sub in steps.STATE_SUBDIRS:
        (state / sub).mkdir(parents=True, exist_ok=True)
    bug = state / "bug-reports" / BUG_NAME
    bug.write_bytes(b'{"t3": true}')
    os.utime(bug, (time.time() - 3600, time.time() - 3600))  # older than the gate's pull_min_age_s
    upload = state / "contributions-inbox" / INBOX_NAME
    upload.write_bytes(b"\xff\xd8\xffupload")  # 9 bytes
    os.utime(upload, (time.time() - 3600, time.time() - 3600))
    (state / "contributions-inbox" / ".uploading").mkdir()  # the backend's staging directory: skipped by `pull-list inbox`

    name = "staging-t3-host-" + secrets.token_hex(4)
    try:
        logs = _start(name, state)
        yield {"name": name, "state": state, "logs": logs}
    finally:
        _run(["docker", "rm", "-f", "-v", name])


@pytest.fixture(scope="module")
def results(host):
    name = host["name"]
    assert _exec(name, "mkdir", "-p", "/tmp/keys").returncode == 0
    for k in steps.KEY_NAMES:
        cp = _run(["docker", "cp", str(host["state"] / "keys" / k), f"{name}:/tmp/keys/{k}"])
        assert cp.returncode == 0, cp.stderr
    assert _exec(name, "sh", "-c", "chown root:root /tmp/keys/* && chmod 600 /tmp/keys/*").returncode == 0
    cp = _run(["docker", "cp", str(HERE / "host_container_checks.sh"), f"{name}:/tmp/checks.sh"])
    assert cp.returncode == 0, cp.stderr
    run = _exec(name, "bash", "/tmp/checks.sh", timeout=600)
    print(run.stdout)
    print(run.stderr[-2000:])
    assert "DONE" in run.stdout, "the check script did not finish"
    parsed = {}
    for line in run.stdout.splitlines():
        m = re.match(r"(PASS|FAIL) (\S+)(?: (.*))?$", line)
        if m:
            parsed[m.group(2)] = (m.group(1), m.group(3) or "")
    return parsed


REQUIRED = """marker_written sshd_listening socat_relay_running sshd_config_valid dropin_is_prods_template gate_installed_from_prod
sshd_password_auth_off sshd_it_permitopen host_keys_persisted admin_key_has_no_private_half images_owner_mode bug_reports_owner_mode
contributions_inbox_owner_mode images_work_retired_one_mount rename_work_to_images verb_handshake_runs_gate verb_pull_list_through_gate
verb_pull_list_inbox_through_gate verb_delete_verified_inbox_through_gate verb_pull_list_inbox_reports_a_fifo
verb_delete_verified_inbox_keeps_a_fifo gate_fifo_swap_never_blocks verb_shell_refused
tunnel_reaches_postgres_through_socat tunnel_not_other_port tunnel_not_db_directly tunnel_not_sshd verb_key_cannot_forward
tunnel_runs_nothing upload_lands_in_chroot upload_cannot_list_etc upload_cannot_see_images upload_no_shell
upload_key_not_valid_for_verb_account password_login_refused gate_conf_root_0644 gate_conf_it_floor_default
gate_conf_it_other_keys_from_example gate_conf_only_it_section""".split()


@pytest.mark.parametrize("check", REQUIRED)
def test_host_accounts_match_prod_rules(results, check):
    assert check in results, f"check {check} did not run"
    status, why = results[check]
    assert status == "PASS", why


def test_setup_host_ran_unchanged_and_without_errors(host):
    assert "staging-host: setup-host.sh done" in host["logs"]
    assert "setup-host: done for it" in host["logs"]
    assert "rolled back" not in host["logs"]


def test_published_port_answers_ssh_on_loopback(host):
    out = _run(["docker", "port", host["name"], "22/tcp"]).stdout.strip().splitlines()
    assert out and all(line.startswith("127.0.0.1:") for line in out)
    port = int(out[0].rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        assert sock.recv(64).startswith(b"SSH-2.0-OpenSSH")


def test_restart_skips_setup_and_recreate_keeps_the_host_key(host, results):
    name = host["name"]
    before = _exec(name, "cat", "/etc/ssh/ssh_host_ed25519_key.pub").stdout
    assert before.startswith("ssh-ed25519 ")
    assert _run(["docker", "restart", name]).returncode == 0
    for _ in range(60):
        logs = _run(["docker", "logs", name])
        if "setup-host.sh not run again" in logs.stdout + logs.stderr:
            break
        time.sleep(0.5)
    else:
        pytest.fail("restart did not skip setup-host.sh")
    # a new container (what `down` + `up` does) runs setup-host.sh again but keeps the persisted host key
    _run(["docker", "rm", "-f", "-v", name])
    _start(name, host["state"])
    assert _exec(name, "cat", "/etc/ssh/ssh_host_ed25519_key.pub").stdout == before


# ------------------------------------------------------------------------------------------------ E4: the staging gate floor

GATE_FLOOR = "STAGING_GATE_FREE_FLOOR_PCT"


def _it_floor(name):
    out = _exec(name, "python3", "-c", "import configparser; c = configparser.ConfigParser(interpolation=None, "
                "inline_comment_prefixes=('#',)); c.read('/etc/memes/gate.conf'); print(c['it']['free_floor_pct'])")
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_gate_floor_follows_the_env_var_and_is_reapplied_idempotently_on_restart(host):
    name = "staging-e4-host-" + secrets.token_hex(4)
    try:
        _start(name, host["state"], env={GATE_FLOOR: "7.5"})
        assert _it_floor(name) == "7.5"
        before = _exec(name, "cat", "/etc/memes/gate.conf").stdout
        assert _run(["docker", "restart", name]).returncode == 0
        for _ in range(60):
            logs = _run(["docker", "logs", name])
            if (logs.stdout + logs.stderr).count("Server listening on") >= 2:
                break
            time.sleep(0.5)
        else:
            pytest.fail("sshd did not come back after the restart")
        assert "gate.conf [it] free_floor_pct = 7.5" in logs.stdout + logs.stderr
        assert _exec(name, "cat", "/etc/memes/gate.conf").stdout == before, "applying the floor again changes nothing"
        assert _exec(name, "stat", "-c", "%U %G %a", "/etc/memes/gate.conf").stdout.strip() == "root root 644"
    finally:
        _run(["docker", "rm", "-f", "-v", name])


@pytest.mark.parametrize("value", ["abc", "-1", "101", "100.5", "1e2", "5 ", "1.", "0x10"])
def test_gate_floor_refuses_a_bad_value_with_one_line(host, value):
    name = "staging-e4-bad-" + secrets.token_hex(4)
    try:
        run = _run(["docker", "run", "--name", name, "-e", f"{GATE_FLOOR}={value}", IMAGE], timeout=120)
        assert run.returncode != 0
        lines = [line for line in (run.stdout + run.stderr).splitlines() if line.strip()]
        assert len(lines) == 1 and GATE_FLOOR in lines[0], lines
    finally:
        _run(["docker", "rm", "-f", "-v", name])
