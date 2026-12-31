"""Guards of the local staging stack definition (A0, deploy/staging): the overlays only add staging values on top of the prod compose
files, publish nothing beyond the loopback (the Caddy HTTPS port on the LAN address only through compose.lan.yaml), never name a prod
network, and the staging Caddyfile serves `it` with the shared prod snippet. Pure YAML and text; no docker is started."""
import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.sync.caddy_helpers import effective_prod_caddyfile

ROOT = Path(__file__).resolve().parents[2]
PROD = ROOT / "deploy" / "prod"
STAGING = ROOT / "deploy" / "staging"

# sha256 of the effective prod Caddyfile: before the snippets moved to snippets.caddy (commit 798d5018) it was
# 9d0b9a500db3e34225d512c98aab67bc92771ea624f2ecf610e0dcdb7d2ed954; auth A6 added the 45MiB handle of /api/contributions/uploads
# (a deliberate change of the edge); the site files of other applications added the last import; the metrics relay (#330) added :9181, its server block and
# the source rule of :9180; guest access (#342) added the X-Robots-Tag headers of memes_site and nothing else; the separate Prometheus of
# applications (#340) added `prometheus-apps` to the names :9181 refuses; the takedown switch (#343) added /api/hidden-images/* to the
# @files sandbox matcher, and nothing else: without that path the text still hashes to
# 7948d9cc29752b246d5e54360a6f80542a3df4d25c85b377d26ee8c284195557 (re-pin only with such a change).
EFFECTIVE_PROD_CADDYFILE_SHA256 = "3b22063518aa1ec30635078ad95848d176ba73c3af1ea5c8bb825489adc2b127"


# ------------------------------------------------------------------------------------------------ compose loading and merging

class Override(list):
    """A sequence tagged !override: replaces the base sequence instead of being merged with it."""


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_constructor("!override", lambda loader, node: Override(loader.construct_sequence(node)))

# compose replaces these sequences when an overlay sets them; every other sequence is merged (ports, volumes, ...).
_REPLACED = {"command", "entrypoint"}


def merge(base, over, key=None):
    """Compose's merge rules for what these files use: maps merge recursively, `command` and !override sequences replace, other
    sequences append the overlay's new items (volumes with the same container target are replaced)."""
    if isinstance(over, Override) or key in _REPLACED:
        return list(over)
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = merge(base[k], v, k) if k in base else (list(v) if isinstance(v, Override) else v)
        return out
    if isinstance(base, list) and isinstance(over, list):
        if key == "volumes":
            def target(v):
                return str(v).split(":")[-2] if str(v).endswith((":ro", ":rw")) else str(v).split(":")[-1]
            replaced = {target(v) for v in over}
            return [v for v in base if target(v) not in replaced] + list(over)
        return list(base) + [v for v in over if v not in base]
    return over


def load(path):
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)


def merged_stack():
    return merge(load(PROD / "compose.yaml"), load(STAGING / "compose.staging.yaml"))


def merged_edge():
    edge = merge(load(PROD / "edge" / "compose.yaml"), load(STAGING / "edge" / "compose.staging.yaml"))
    return merge(edge, load(STAGING / "edge" / "compose.lan.yaml"))


STAGING_COMPOSE_FILES = [PROD / "compose.yaml", STAGING / "compose.staging.yaml", PROD / "edge" / "compose.yaml",
                         STAGING / "edge" / "compose.staging.yaml", STAGING / "edge" / "compose.lan.yaml"]


# --------------------------------------------------------------------------------------------------------------- overlays

def test_overlay_only_adds_staging_values():
    prod = load(PROD / "compose.yaml")
    stack = merged_stack()
    assert set(stack["services"]) == set(prod["services"]) | {"host", "devclone"}, \
        "the overlay adds only the ssh host and the dev clone and removes nothing"
    for name, svc in prod["services"].items():
        for key in ("read_only", "cap_drop", "security_opt", "image", "user", "volumes", "tmpfs", "mem_limit", "pids_limit",
                    "healthcheck", "network_mode", "profiles", "environment"):
            if (name, key) == ("db", "volumes"):
                continue  # the data mount, checked below
            if (name, key) == ("backend", "environment"):
                continue  # prod's plus the staging CORS origins, checked below
            assert stack["services"][name].get(key) == svc.get(key), f"{name}.{key} differs from prod"
    db_prod = [v for v in prod["services"]["db"]["volumes"] if not v.endswith(":/var/lib/postgresql")]
    db_staging = stack["services"]["db"]["volumes"]
    assert [v for v in db_staging if not v.endswith(":/var/lib/postgresql")] == db_prod
    assert [v for v in db_staging if v.endswith(":/var/lib/postgresql")] == ["staging_pgdata:/var/lib/postgresql"]
    assert stack["volumes"]["staging_pgdata"] == {}
    backend = stack["services"]["backend"]
    assert backend["environment"]["APP_STAGE"] == "prod"
    assert backend["environment"]["APP_ENV"] == "${MEMES_ENV:?set MEMES_ENV}"
    # auth A1 (R10): the only environment staging adds is the backend's CORS block (its own origins: the redirect URI and the
    # cookie Origin check); the five auth variables come from prod's own lines, filled from staging.env
    assert backend["environment"] == {**prod["services"]["backend"]["environment"],
                                      "CORS": "${STAGING_BACKEND_CORS:?run python -m tools.staging init again}"}
    for key in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "AUTH_STATE_SECRET", "AUTH_BOOTSTRAP_ADMIN_EMAIL",
                "GOOGLE_OAUTH_ANDROID_CLIENT_IDS"):
        assert key in backend["environment"], key
    example = env_example()
    assert example["MEMES_ENV"] == "it" and example["EDGE_ALIAS"] == "api-it" and example["BACKEND_TAG"] == "staging"
    assert example["PROJECT_SUBNET"] == "172.31.13.0/24"
    assert example["PGDATA_DIR"] == "staging_pgdata", "prod's own data line names the named volume too"


def test_host_service_runs_the_prod_provisioning_on_the_loopback():
    host = load(STAGING / "compose.staging.yaml")["services"]["host"]
    assert host["build"] == "../staging/host", "relative to deploy/prod, the directory of the first compose file"
    assert (PROD / host["build"]).resolve() == (STAGING / "host").resolve()
    assert host["ports"] == ["127.0.0.1:${STAGING_SSH_PORT:?set STAGING_SSH_PORT}:22"]
    assert host["networks"] == ["internal"]
    volumes = host["volumes"]
    assert ".:/opt/deploy/prod:ro" in volumes, "deploy/prod read-only: setup-host.sh, the sshd templates and the gate, unchanged"
    state = "${STAGING_STATE_DIR:?set STAGING_STATE_DIR}"
    assert f"{state}/files:/srv/memes/it/files" in volumes
    assert "${BUG_REPORTS_DIR:?set BUG_REPORTS_DIR}:/srv/memes/it/bug-reports" in volumes
    # auth A6: the same host directory the backend writes contributor uploads into (prod compose: /data/contributions-inbox)
    assert "${CONTRIBUTIONS_INBOX_DIR:?set CONTRIBUTIONS_INBOX_DIR}:/srv/memes/it/contributions-inbox" in volumes
    assert "CONTRIBUTIONS_INBOX_DIR" in env_example()
    assert f"{state}/host-keys:/var/lib/staging-host/hostkeys" in volumes
    key_mounts = [v for v in volumes if "}/keys" in v]
    assert key_mounts == [f"{state}/keys/{k}.pub:/run/staging-keys/{k}.pub:ro" for k in ("tunnel", "verb", "upload")], \
        "only the public keys, read-only"
    # the backend serves the directory the host's gate commits into
    example = env_example()
    assert "IMAGES_DIR" in example and "STAGING_STATE_DIR" in example


def test_host_dockerfile_is_pinned_and_runs_setup_host_unchanged():
    dockerfile = (STAGING / "host" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM debian:trixie-slim@sha256:[0-9a-f]{64}$", dockerfile, re.M)
    for pkg in ("openssh-server", "openssh-client", "python3", "findutils", "procps", "socat"):
        assert pkg in dockerfile, pkg
    entry = (STAGING / "host" / "entrypoint.sh").read_text(encoding="utf-8")
    assert 'bash "$DEPLOY/host/setup-host.sh" it --admin-user staging' in entry
    assert "--skip-systemd" in entry and "DEPLOY=/opt/deploy/prod" in entry
    assert "socat TCP-LISTEN:6436,bind=127.0.0.1,fork,reuseaddr TCP:db:5432" in entry
    assert entry.rstrip().endswith("exec /usr/sbin/sshd -D -e")


def test_backend_command_differs_from_prod_only_in_the_trusted_proxy_subnet():
    prod = load(PROD / "compose.yaml")["services"]["backend"]["command"]
    staging = merged_stack()["services"]["backend"]["command"]
    assert len(prod) == len(staging)
    diff = [(a, b) for a, b in zip(prod, staging) if a != b]
    assert diff == [("172.30.0.0/24", "172.30.10.0/24")]


def test_no_port_binds_beyond_loopback():
    for which, doc in (("stack", merged_stack()), ("edge", merged_edge())):
        for name, svc in doc["services"].items():
            for port in svc.get("ports", []):
                text = str(port)
                assert text.startswith("127.0.0.1:") or text.startswith("${STAGING_LAN_BIND:?"), f"{which}/{name}: {text}"
    caddy_ports = merged_edge()["services"]["caddy"]["ports"]
    assert caddy_ports == ["127.0.0.1:${STAGING_HTTPS_PORT:?set STAGING_HTTPS_PORT}:443",
                           "${STAGING_LAN_BIND:?set STAGING_LAN_BIND (only with --lan-ip)}:${STAGING_HTTPS_PORT:?set STAGING_HTTPS_PORT}:443"]
    # without the LAN overlay only the loopback bind is left (prod's 80/443 are overridden, not merged)
    edge = merge(load(PROD / "edge" / "compose.yaml"), load(STAGING / "edge" / "compose.staging.yaml"))
    assert edge["services"]["caddy"]["ports"] == ["127.0.0.1:${STAGING_HTTPS_PORT:?set STAGING_HTTPS_PORT}:443"]


def test_staging_caddy_stays_off_the_prod_networks_and_site_folder():
    caddy = merged_edge()["services"]["caddy"]
    assert caddy["networks"] == ["edge"], "edge-apps exists only on the VPS"
    sites = [v for v in caddy["volumes"] if v.endswith(":/etc/caddy/sites.d:ro")]
    assert sites == ["../../staging/edge/sites.d:/etc/caddy/sites.d:ro"]
    assert (STAGING / "edge" / "sites.d" / ".gitkeep").is_file()


def test_network_names_are_staging_only():
    stack, edge = merged_stack(), merged_edge()
    assert stack["networks"]["edge"]["name"] == "memes-staging-edge"
    assert stack["networks"]["edge"]["external"] is False
    assert stack["networks"]["edge"]["ipam"]["config"] == [{"subnet": "172.30.10.0/24"}]
    assert edge["networks"]["edge"] == {"name": "memes-staging-edge", "external": True}
    for path in STAGING_COMPOSE_FILES[1::2] + [STAGING / "edge" / "compose.lan.yaml"]:
        text = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))
        assert not re.search(r"memes-edge\b(?!-)", text.replace("memes-staging-edge", "")), path
        assert "memes-it" not in text.replace("memes-staging-it", ""), path


def test_staging_edge_mounts_its_caddyfile_the_shared_snippet_and_the_web_build():
    volumes = merged_edge()["services"]["caddy"]["volumes"]
    assert "../../staging/edge/Caddyfile:/etc/caddy/Caddyfile:ro" in volumes
    assert "./Caddyfile:/etc/caddy/Caddyfile:ro" not in volumes
    assert "./snippets.caddy:/etc/caddy/snippets.caddy:ro" in volumes
    assert "${WEB_ROOT_IT:?set WEB_ROOT_IT}:/srv/memes/it/web:ro" in volumes
    assert (PROD / "edge" / "../../staging/edge/Caddyfile").resolve() == (STAGING / "edge" / "Caddyfile").resolve()


# --------------------------------------------------------------------------------------------------------------- Caddy

def test_staging_caddyfile_imports_shared_snippet():
    text = (STAGING / "edge" / "Caddyfile").read_text(encoding="utf-8")
    assert re.search(r"^import snippets\.caddy$", text, re.M)
    assert text.count("import memes_site it api-it") == 2
    # HSTS off (ruling R3): no_hsts comes first in each site, so its deferred delete wraps memes_site's header (proved by
    # test_staging_caddy_container.py on the pinned image)
    assert text.count("\timport no_hsts\n\timport memes_site it api-it") == 2
    assert re.search(r"\(no_hsts\) \{\s*header \{\s*-Strict-Transport-Security\s*defer\s*\}\s*\}", text)
    assert text.count("tls internal") == 2
    assert "local_certs" in text
    assert "basic_auth" not in text
    assert not re.search(r"^\s*email\b", text, re.M), "no ACME account: certificates come from Caddy's local CA"
    assert "https://localhost {" in text and "https://{$STAGING_LAN_HOST} {" in text


def test_staging_global_options_are_prods_minus_email():
    def global_block(text):
        return text[:text.index("\n}\n") + 3]
    relay = re.compile(r"\tservers :9181 \{\n\t\tname relay\n.*?\n\t\}\n", re.S)   # prod only: staging has no relay
    prod, found = relay.subn("", global_block(effective_prod_caddyfile()))
    assert found == 1
    staging = global_block((STAGING / "edge" / "Caddyfile").read_text(encoding="utf-8"))
    prod_lines = [line for line in prod.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    for line in prod_lines:
        if line.strip().startswith("email "):
            continue
        assert line in staging, line


def test_prod_caddyfile_unchanged_in_effect():
    assert hashlib.sha256(effective_prod_caddyfile().encode("utf-8")).hexdigest() == EFFECTIVE_PROD_CADDYFILE_SHA256


# --------------------------------------------------------------------------------------------------------------- env example

def env_example():
    out = {}
    for line in (STAGING / "env" / "staging.env.example").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            key, _, value = line.partition("=")
            out[key] = value
    return out


def test_example_env_has_every_variable():
    keys = set(env_example())
    for path in STAGING_COMPOSE_FILES:
        text = path.read_text(encoding="utf-8")
        required = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*):\?", text))
        assert required <= keys, (path, required - keys)


def test_example_env_holds_no_secret():
    example = env_example()
    for key, value in example.items():
        if key.startswith("MEMES_PW_") or "PASSWORD" in key or "SECRET" in key or key in ("DATABASE_URL", "DATABASE_URL_OWNER"):
            assert value == "", key
    assert "\r" not in (STAGING / "env" / "staging.env.example").read_text(encoding="utf-8")


def test_staging_files_are_lf_only():
    for path in [p for p in STAGING.rglob("*") if p.is_file() and "state" not in p.parts and p.suffix != ".env"]:
        assert b"\r" not in path.read_bytes(), path


# ---------------------------------------------------------------------------------------------------- provision.sh hook

def git_bash():
    git = shutil.which("git")
    if git:
        for candidate in (Path(git).parents[1] / "bin" / "bash.exe", Path(git).parents[1] / "usr" / "bin" / "bash.exe"):
            if candidate.exists():
                return str(candidate)
    path = shutil.which("bash")
    if path and "System32" not in path and "WindowsApps" not in path:
        return path
    return None


@pytest.mark.skipif(git_bash() is None, reason="needs Git Bash or a POSIX bash")
def test_provision_render_honours_the_project_subnet_hook(tmp_path):
    script = PROD / "postgres" / "provision.sh"
    out = tmp_path / "conf"
    env = {"PATH": __import__("os").environ["PATH"], "MEMES_PROJECT_SUBNET": "172.31.13.0/24", "MEMES_DB_CONTAINER": "memes-staging-it-db-1",
           "MSYS_NO_PATHCONV": "1"}
    done = subprocess.run([git_bash(), str(script), "render", "it", out.as_posix()], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    hba = (out / "pg_hba.conf").read_text(encoding="utf-8")
    assert "172.31.13.0/24" in hba and "172.31.3.0/24" not in hba
    # an unknown environment is still refused with the hook set, and a malformed subnet is refused
    bad_env = subprocess.run([git_bash(), str(script), "render", "nope", out.as_posix()], capture_output=True, text=True, env=env)
    assert bad_env.returncode == 2
    bad_subnet = subprocess.run([git_bash(), str(script), "render", "it", out.as_posix()], capture_output=True, text=True,
                                env={**env, "MEMES_PROJECT_SUBNET": "1|2"})
    assert bad_subnet.returncode != 0
    # without the hook the fixed table applies
    plain = subprocess.run([git_bash(), str(script), "render", "it", (tmp_path / "plain").as_posix()], capture_output=True, text=True,
                           env={k: v for k, v in env.items() if k != "MEMES_PROJECT_SUBNET"})
    assert plain.returncode == 0, plain.stderr
    assert "172.31.3.0/24" in (tmp_path / "plain" / "pg_hba.conf").read_text(encoding="utf-8")
    # the subnet hook alone (no MEMES_DB_CONTAINER: not the staging stack) is ignored, with a warning
    alone = subprocess.run([git_bash(), str(script), "render", "it", (tmp_path / "alone").as_posix()], capture_output=True, text=True,
                           env={k: v for k, v in env.items() if k != "MEMES_DB_CONTAINER"})
    assert alone.returncode == 0, alone.stderr
    hba = (tmp_path / "alone" / "pg_hba.conf").read_text(encoding="utf-8")
    assert "172.31.3.0/24" in hba and "172.31.13.0/24" not in hba
    assert "MEMES_PROJECT_SUBNET is ignored" in alone.stderr


FAKE_PSQL = """#!/bin/sh
# psql stand-in: -d postgres answers whether memes_it exists, -d memes_it whether alembic_version exists
case "$*" in
    *"-d postgres"*) [ -n "$FAKE_PG_FAIL" ] && exit 2; printf '%s\n' "$FAKE_DB_EXISTS" ;;
    *"-d memes_it"*) [ -n "$FAKE_IT_FAIL" ] && exit 2; printf '%s\n' "$FAKE_SCHEMA" ;;
    *) exit 9 ;;
esac
"""


@pytest.mark.skipif(git_bash() is None, reason="needs Git Bash or a POSIX bash")
@pytest.mark.parametrize("fake, expected", [
    ({"FAKE_DB_EXISTS": "", "FAKE_SCHEMA": ""}, "first"),           # no database memes_it
    ({"FAKE_DB_EXISTS": "1", "FAKE_SCHEMA": "f"}, "first"),         # database, no alembic_version (apply ran, migrate did not)
    ({"FAKE_DB_EXISTS": "1", "FAKE_SCHEMA": "t"}, 0),               # migrated database: the release path
    ({"FAKE_PG_FAIL": "1", "FAKE_DB_EXISTS": "", "FAKE_SCHEMA": ""}, 1),   # the server does not answer: neither
    ({"FAKE_IT_FAIL": "1", "FAKE_DB_EXISTS": "1", "FAKE_SCHEMA": ""}, 1),
])
def test_provision_probe_script_tells_first_provisioning_from_an_existing_schema(tmp_path, fake, expected):
    from tools import staging_steps as steps
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "psql").write_bytes(FAKE_PSQL.encode("ascii"))
    script = steps.provision_probe_step().argv[-1]
    # the stub goes first on PATH inside bash; $PWD is bash's own spelling of bin_dir (a drive letter's colon would split PATH)
    done = subprocess.run([git_bash(), "-c", f'export PATH="$PWD:$PATH"; chmod +x psql; {script}'], cwd=bin_dir,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                          env={**__import__("os").environ, **fake})
    want = steps.PROBE_FIRST_PROVISIONING if expected == "first" else expected
    assert done.returncode == want, (done.stdout, done.stderr)


@pytest.mark.skipif(shutil.which("docker") is None, reason="needs the docker cli (config only, nothing is started)")
def test_docker_compose_config_validates_the_merged_staging_files(tmp_path):
    envfile = tmp_path / "staging.env"
    values = dict(env_example())
    for key, value in list(values.items()):
        if not value and key != "STAGING_LAN_BIND":
            values[key] = "x" * 24 if key.startswith("MEMES_PW_") or "PASSWORD" in key or "URL" in key else (tmp_path / key.lower()).as_posix()
    values["STAGING_LAN_BIND"] = "192.168.1.50"
    values["STAGING_LAN_HOST"] = "192.168.1.50"
    # what init writes (quotes, brackets and braces must reach the container unchanged)
    values["STAGING_BACKEND_CORS"] = ('{origins=["https://localhost:18443","https://192.168.1.50:18443"],allow_credentials=false,'
                                      'dynaconf_merge=false}')
    envfile.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
    stack = subprocess.run(["docker", "compose", "-p", "memes-staging-it", "-f", str(PROD / "compose.yaml"), "-f",
                            str(STAGING / "compose.staging.yaml"), "--env-file", str(envfile), "--profile", "ops", "--profile", "devclone",
                            "config", "--format", "json"],
                           capture_output=True, text=True)
    if "Cannot connect" in stack.stderr or "error during connect" in stack.stderr:
        pytest.skip("docker cli cannot run compose here")
    assert stack.returncode == 0, stack.stderr
    edge = subprocess.run(["docker", "compose", "-p", "memes-staging-edge", "-f", str(PROD / "edge" / "compose.yaml"), "-f",
                           str(STAGING / "edge" / "compose.staging.yaml"), "-f", str(STAGING / "edge" / "compose.lan.yaml"),
                           "--env-file", str(envfile), "config", "--format", "json"], capture_output=True, text=True)
    assert edge.returncode == 0, edge.stderr
    import json
    stack_cfg, edge_cfg = json.loads(stack.stdout), json.loads(edge.stdout)
    assert stack_cfg["networks"]["edge"]["name"] == "memes-staging-edge"
    assert not stack_cfg["networks"]["edge"].get("external")
    assert edge_cfg["networks"]["edge"]["name"] == "memes-staging-edge" and edge_cfg["networks"]["edge"]["external"]
    published = [(p.get("host_ip"), p.get("published"), p["target"]) for p in edge_cfg["services"]["caddy"]["ports"]]
    assert sorted(published) == [("127.0.0.1", "18443", 443), ("192.168.1.50", "18443", 443)]
    for svc in stack_cfg["services"].values():
        for p in svc.get("ports", []):
            assert p.get("host_ip") == "127.0.0.1"
    mounts = {v["target"]: v.get("source", "") for v in edge_cfg["services"]["caddy"]["volumes"]}
    assert mounts["/etc/caddy/Caddyfile"].replace("\\", "/").endswith("deploy/staging/edge/Caddyfile")
    assert mounts["/etc/caddy/snippets.caddy"].replace("\\", "/").endswith("deploy/prod/edge/snippets.caddy")
    data = [v for v in stack_cfg["services"]["db"]["volumes"] if v["target"] == "/var/lib/postgresql"]
    assert len(data) == 1 and data[0]["type"] == "volume" and data[0]["source"] == "staging_pgdata"
    assert stack_cfg["volumes"]["staging_pgdata"]["name"] == "memes-staging-it_staging_pgdata"
    host = stack_cfg["services"]["host"]
    assert [(p.get("host_ip"), p.get("published"), p["target"]) for p in host["ports"]] == [("127.0.0.1", "12222", 22)]
    assert host["build"]["context"].replace("\\", "/").endswith("deploy/staging/host")
    host_mounts = {v["target"]: v for v in host["volumes"]}
    assert host_mounts["/opt/deploy/prod"]["source"].replace("\\", "/").endswith("deploy/prod")
    assert host_mounts["/opt/deploy/prod"]["read_only"] is True
    assert all(host_mounts[f"/run/staging-keys/{k}.pub"]["read_only"] for k in ("tunnel", "verb", "upload"))
    assert list(host["networks"]) == ["internal"]
    assert host["environment"] == {"STAGING_GATE_FREE_FLOOR_PCT": "2"}, "the env file's value reaches the host"
    backend_cmd = stack_cfg["services"]["backend"]["command"]
    assert backend_cmd[backend_cmd.index("--forwarded-allow-ips") + 1] == "172.30.10.0/24"
    assert stack_cfg["services"]["backend"]["environment"]["CORS"] == values["STAGING_BACKEND_CORS"]
    devclone = stack_cfg["services"]["devclone"]
    assert [(p.get("host_ip"), p.get("published"), p["target"]) for p in devclone["ports"]] == [("127.0.0.1", "15446", 5432)]
    volumes = [(v["type"], v["source"], v["target"]) for v in devclone["volumes"]]
    assert volumes == [("volume", "staging_devclone", "/var/lib/postgresql")]
    assert stack_cfg["volumes"]["staging_devclone"]["name"] == "memes-staging-it_staging_devclone"
    assert list(devclone["networks"]) == ["devclone"] and devclone["image"] == stack_cfg["services"]["db"]["image"]


def test_devclone_is_profiled_and_uses_the_db_image():
    stack = merged_stack()
    devclone = stack["services"]["devclone"]
    assert devclone["profiles"] == ["devclone"], "`up` never starts the dev clone; clone-dev does"
    assert devclone["image"] == stack["services"]["db"]["image"] and "@sha256:" in devclone["image"]
    assert devclone["ports"] == ["127.0.0.1:${STAGING_DEVCLONE_PORT:?set STAGING_DEVCLONE_PORT}:5432"]
    assert devclone["volumes"] == ["staging_devclone:/var/lib/postgresql"], "a named volume, never a state/ bind mount (initdb)"
    assert "edge" not in devclone["networks"]
    assert stack["volumes"]["staging_devclone"] == {}


def test_host_gets_the_staging_gate_free_space_floor():
    """E4: the staging gate's free-space floor (default 2 %, prod keeps the example's 10 %) is passed to the host, whose entrypoint
    applies it to the [it] section of /etc/memes/gate.conf on every start."""
    host = load(STAGING / "compose.staging.yaml")["services"]["host"]
    assert host["environment"] == {"STAGING_GATE_FREE_FLOOR_PCT": "${STAGING_GATE_FREE_FLOOR_PCT:-2}"}
    assert env_example()["STAGING_GATE_FREE_FLOOR_PCT"] == "2"
    entry = (STAGING / "host" / "entrypoint.sh").read_text(encoding="utf-8")
    assert "${STAGING_GATE_FREE_FLOOR_PCT:-2}" in entry
    assert re.search(r"^free_floor_pct\s*=\s*10\b", (PROD / "gate.conf.example").read_text(encoding="utf-8"), re.M), \
        "prod keeps 10"


def test_guest_access_can_be_tried_on_staging_through_its_env_file():
    """The same line as on the VPS: closed unless staging.env says guest (deploy/staging/README.md, "Guest access")."""
    assert merged_stack()["services"]["backend"]["environment"]["AUTH__ANONYMOUS_ACCESS"] == "${AUTH_ANONYMOUS_ACCESS:-closed}"
    lines = (STAGING / "env" / "staging.env.example").read_text(encoding="utf-8").splitlines()
    assert "AUTH_ANONYMOUS_ACCESS=" in lines
