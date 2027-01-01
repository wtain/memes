"""tools.staging (A0): init/up/down/reset/status with a fake runner and a fake port prober. Nothing here starts docker, builds an image,
binds a port or writes outside tmp_path (the real git is only asked whether paths are tracked)."""
import re
import subprocess

import pytest

from tools import staging
from tools import staging_steps as steps

PW = re.compile(r"[A-Za-z0-9+/=_.~-]{24,}")
PASSWORD_KEYS = ("MEMES_PW_OWNER", "MEMES_PW_APP", "MEMES_PW_SYNC_W", "MEMES_PW_SYNC_R", "MEMES_PW_RO")


class FakeRunner:
    def __init__(self, fail=None):
        self.fail = fail or {}
        self.steps = []

    def run(self, step):
        self.steps.append(step)
        return self.fail.get(step.name, 0)


def not_tracked(path):
    return False


def free(port, host="127.0.0.1"):
    return False


def run(tmp_path, *argv, runner=None, prober=free, is_tracked=not_tracked, confirm=None):
    return staging.main(list(argv), root=tmp_path, runner=runner or FakeRunner(), port_in_use=prober, is_tracked=is_tracked,
                        confirm=confirm or (lambda prompt: ""))


def env_values(tmp_path):
    return steps.load_config(steps.env_file(tmp_path), root=tmp_path).values


# ------------------------------------------------------------------------------------------------------------------ init

def test_init_writes_env_with_defaults_and_random_passwords(tmp_path, capsys):
    assert run(tmp_path, "init") == 0
    values = env_values(tmp_path)
    assert values["STAGING_HTTPS_PORT"] == "18443" and values["STAGING_SSH_PORT"] == "12222"
    assert values["STAGING_DEVCLONE_PORT"] == "15446" and values["PG_PORT"] == "16446" and values["STAGING_TUNNEL_PORT"] == "17436"
    passwords = [values[k] for k in PASSWORD_KEYS]
    assert all(PW.fullmatch(p) for p in passwords) and len(set(passwords)) == 5
    assert PW.fullmatch(values["POSTGRES_PASSWORD"]) and values["POSTGRES_PASSWORD"] not in passwords
    assert values["DATABASE_URL"] == f"postgresql+asyncpg://memes_it_app:{values['MEMES_PW_APP']}@db:5432/memes_it"
    assert values["DATABASE_URL_OWNER"] == f"postgresql+asyncpg://memes_it_owner:{values['MEMES_PW_OWNER']}@/memes_it?host=/var/run/postgresql"
    assert values["MEMES_ENV"] == "it" and values["PROJECT_SUBNET"] == "172.31.13.0/24" and values["BACKEND_TAG"] == "staging"
    assert values["STAGING_LAN_BIND"] == "" and values["STAGING_LAN_HOST"] == "127.0.0.1"
    state = (tmp_path / "deploy" / "staging" / "state").as_posix()
    assert values["PGDATA_DIR"] == "staging_pgdata" and values["WEB_ROOT_IT"] == f"{state}/web"
    # every key of the example, nothing more
    example = steps.load_config(steps.ROOT / "deploy" / "staging" / "env" / "staging.env.example", root=tmp_path, check=False).values
    assert set(values) == set(example)
    out = capsys.readouterr()
    for p in passwords:
        assert p not in out.out and p not in out.err, "init never prints a password"


def test_default_env_file_is_ignored_and_untracked_by_git():
    path = steps.env_file(steps.ROOT)
    assert staging.git_tracked(path) is False
    assert subprocess.run(["git", "-C", str(steps.ROOT), "check-ignore", "-q", str(path)]).returncode == 0
    assert staging.git_tracked(steps.ROOT / "deploy" / "prod" / "compose.yaml") is True
    # the example (no secret) must stay committable: the generic env/ rule of .gitignore would otherwise hide the directory
    assert subprocess.run(["git", "-C", str(steps.ROOT), "check-ignore", "-q", str(steps.EXAMPLE)]).returncode == 1


def test_init_twice_keeps_values(tmp_path):
    assert run(tmp_path, "init") == 0
    first = env_values(tmp_path)
    # ports now "busy" (the running stack holds them): a second init keeps everything and does not probe again
    assert run(tmp_path, "init", prober=lambda port, host="127.0.0.1": True) == 0
    assert env_values(tmp_path) == first
    # --lan-ip later only adds the LAN bind
    assert run(tmp_path, "init", "--lan-ip", "192.168.1.50") == 0
    third = env_values(tmp_path)
    assert third["STAGING_LAN_BIND"] == "192.168.1.50" and third["STAGING_LAN_HOST"] == "192.168.1.50"
    lan_keys = ("STAGING_LAN", "STAGING_BACKEND_CORS")   # the CORS origins follow the LAN address
    assert {k: v for k, v in third.items() if not k.startswith(lan_keys)} == {k: v for k, v in first.items() if not k.startswith(lan_keys)}


LOCAL_CORS = '{origins=["https://localhost:18443"],allow_credentials=false,dynaconf_merge=false}'
LAN_CORS = '{origins=["https://localhost:18443","https://192.168.1.50:18443"],allow_credentials=false,dynaconf_merge=false}'


def test_init_writes_the_auth_keys(tmp_path, capsys):
    """Auth A1 (R1, R10): a random state secret, `not-configured` Google placeholders (non-empty, so the prod startup check
    passes; sign-in fails until the owner fills real values), no bootstrap admin, and the backend's CORS origins."""
    assert run(tmp_path, "init") == 0
    values = env_values(tmp_path)
    assert PW.fullmatch(values["AUTH_STATE_SECRET"]) and len(values["AUTH_STATE_SECRET"]) >= 32
    assert values["AUTH_STATE_SECRET"] not in [values[k] for k in PASSWORD_KEYS]
    assert values["GOOGLE_OAUTH_CLIENT_ID"] == "not-configured"
    assert values["GOOGLE_OAUTH_CLIENT_SECRET"] == "not-configured"
    assert values["AUTH_BOOTSTRAP_ADMIN_EMAIL"] == ""
    assert values["STAGING_BACKEND_CORS"] == LOCAL_CORS
    assert values["AUTH_STATE_SECRET"] not in capsys.readouterr().out


def test_init_adds_the_lan_origin_and_follows_the_https_port(tmp_path):
    assert run(tmp_path, "init", "--lan-ip", "192.168.1.50") == 0
    assert env_values(tmp_path)["STAGING_BACKEND_CORS"] == LAN_CORS
    path = steps.env_file(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace("STAGING_HTTPS_PORT=18443", "STAGING_HTTPS_PORT=18444"),
                    encoding="utf-8")
    assert run(tmp_path, "init") == 0
    assert env_values(tmp_path)["STAGING_BACKEND_CORS"] == LAN_CORS.replace("18443", "18444")


def test_init_keeps_the_owners_google_values(tmp_path):
    assert run(tmp_path, "init") == 0
    path = steps.env_file(tmp_path)
    text = path.read_text(encoding="utf-8")
    secret = env_values(tmp_path)["AUTH_STATE_SECRET"]
    for key, value in (("GOOGLE_OAUTH_CLIENT_ID", "123.apps.googleusercontent.com"), ("GOOGLE_OAUTH_CLIENT_SECRET", "real-secret"),
                       ("AUTH_BOOTSTRAP_ADMIN_EMAIL", "owner@example.com")):
        text = re.sub(rf"(?m)^{key}=.*$", f"{key}={value}", text)
    path.write_text(text, encoding="utf-8")
    assert run(tmp_path, "init") == 0
    values = env_values(tmp_path)
    assert values["GOOGLE_OAUTH_CLIENT_ID"] == "123.apps.googleusercontent.com"
    assert values["GOOGLE_OAUTH_CLIENT_SECRET"] == "real-secret"
    assert values["AUTH_BOOTSTRAP_ADMIN_EMAIL"] == "owner@example.com"
    assert values["AUTH_STATE_SECRET"] == secret


def test_an_env_file_from_before_auth_is_refused_until_init_runs_again(tmp_path):
    assert run(tmp_path, "init") == 0
    path = steps.env_file(tmp_path)
    keys = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "AUTH_STATE_SECRET", "AUTH_BOOTSTRAP_ADMIN_EMAIL",
            "STAGING_BACKEND_CORS")
    old = "".join(line for line in path.read_text(encoding="utf-8").splitlines(keepends=True) if line.split("=", 1)[0] not in keys)
    path.write_text(old, encoding="utf-8")
    before = env_values_unchecked(tmp_path)
    with pytest.raises(steps.StagingError) as refusal:
        steps.load_config(path, root=tmp_path)
    assert "python -m tools.staging init" in str(refusal.value) and "AUTH_STATE_SECRET" in str(refusal.value)
    assert run(tmp_path, "init") == 0
    after = env_values(tmp_path)
    assert {k: after[k] for k in before} == before   # every older value kept
    assert after["GOOGLE_OAUTH_CLIENT_ID"] == "not-configured" and after["STAGING_BACKEND_CORS"] == LOCAL_CORS


def env_values_unchecked(tmp_path):
    return steps.load_config(steps.env_file(tmp_path), root=tmp_path, check=False).values


def test_the_cors_value_replaces_the_prod_origins(monkeypatch):
    """The backend reads the env var CORS (Dynaconf, envvar_prefix=False): the whole block replaces the YAML one, so the first origin
    (the redirect URI's) is staging's. CORS__ORIGINS would append to the it overlay's list (merge_enabled) instead."""
    from dynaconf import Dynaconf
    env = steps.ROOT / "environments"
    files = [str(env / name) for name in ("settings.yaml", "settings.it.yaml", "settings.prod.yaml", "settings.it.prod.yaml")]
    monkeypatch.setenv("CORS", LAN_CORS)
    built = Dynaconf(envvar_prefix=False, merge_enabled=True, settings_files=files)
    assert list(built.get("cors.origins")) == ["https://localhost:18443", "https://192.168.1.50:18443"]
    assert built.get("cors.allow_credentials") is False


def test_init_refuses_busy_port_naming_it(tmp_path, capsys):
    assert run(tmp_path, "init", prober=lambda port, host="127.0.0.1": port == 15446) == 1
    err = capsys.readouterr().err
    assert "15446" in err and "STAGING_DEVCLONE_PORT" in err
    assert "Traceback" not in err
    assert not steps.env_file(tmp_path).exists()


def test_init_refuses_a_lan_ip_whose_https_port_is_busy(tmp_path, capsys):
    assert run(tmp_path, "init", "--lan-ip", "192.168.1.50", prober=lambda port, host="127.0.0.1": host != "127.0.0.1") == 1
    assert "192.168.1.50:18443" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["not-an-ip", "0.0.0.0", "127.0.0.1", "::"])
def test_init_refuses_a_bad_lan_ip(tmp_path, bad, capsys):
    assert run(tmp_path, "init", "--lan-ip", bad) == 2
    assert "--lan-ip" in capsys.readouterr().err


def test_init_refuses_a_reserved_port_even_in_an_existing_file(tmp_path, capsys):
    assert run(tmp_path, "init") == 0
    path = steps.env_file(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace("PG_PORT=16446", "PG_PORT=5436"), encoding="utf-8")
    assert run(tmp_path, "init") == 1
    assert "5436" in capsys.readouterr().err


def test_init_refuses_tracked_path(tmp_path, capsys):
    assert run(tmp_path, "init", is_tracked=lambda path: True) == 2
    assert "tracked" in capsys.readouterr().err
    assert not steps.env_file(tmp_path).exists()


@pytest.fixture
def posix(monkeypatch):
    monkeypatch.setattr(steps, "is_windows", lambda: False)


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(steps, "is_windows", lambda: True)
    monkeypatch.setenv("USERNAME", "alice")


def test_init_generates_three_keypairs_and_prints_the_ssh_config(tmp_path, capsys, posix):
    runner = FakeRunner()
    assert run(tmp_path, "init", runner=runner) == 0
    keys = tmp_path / "deploy" / "staging" / "state" / "keys"
    assert [s.name for s in runner.steps] == ["keygen-tunnel", "keygen-verb", "keygen-upload"]
    for s, name in zip(runner.steps, ("tunnel", "verb", "upload")):
        assert s.argv[0] == "ssh-keygen" and s.env == {}
        assert s.argv[s.argv.index("-t") + 1] == "ed25519"
        assert s.argv[s.argv.index("-N") + 1] == ""
        assert s.argv[s.argv.index("-f") + 1] == (keys / name).as_posix()
    assert keys.is_dir()
    out = capsys.readouterr().out
    blocks = {}
    for block in out.split("Host ")[1:]:
        alias, *lines = block.strip().splitlines()
        blocks[alias.strip()] = dict(line.strip().split(None, 1) for line in lines if line.startswith("    "))
    assert set(blocks) == {"memes-staging-it", "memes-staging-it-sync", "memes-staging-it-up"}
    expected = {"memes-staging-it": ("memesync-it", "tunnel"), "memes-staging-it-sync": ("memesync-it", "verb"),
                "memes-staging-it-up": ("memeup-it", "upload")}
    for alias, (user, key) in expected.items():
        assert blocks[alias] == {"HostName": "127.0.0.1", "Port": "12222", "User": user,
                                 "IdentityFile": (keys / key).as_posix(), "IdentitiesOnly": "yes"}, alias


def test_init_keeps_existing_keys(tmp_path, posix):
    keys = tmp_path / "deploy" / "staging" / "state" / "keys"
    keys.mkdir(parents=True)
    (keys / "verb").write_text("existing", encoding="utf-8")
    (keys / "verb.pub").write_text("ssh-ed25519 AAAA existing", encoding="utf-8")
    runner = FakeRunner()
    assert run(tmp_path, "init", runner=runner) == 0
    assert [s.name for s in runner.steps] == ["keygen-tunnel", "keygen-upload"]
    assert (keys / "verb").read_text(encoding="utf-8") == "existing"


def test_init_reports_a_failed_keygen(tmp_path, capsys):
    assert run(tmp_path, "init", runner=FakeRunner(fail={"keygen-verb": 1})) == 1
    err = capsys.readouterr().err
    assert "keygen-verb" in err and "Traceback" not in err


def test_init_restricts_key_acls_on_windows(tmp_path, windows):
    runner = FakeRunner()
    assert run(tmp_path, "init", runner=runner) == 0
    keys = tmp_path / "deploy" / "staging" / "state" / "keys"
    assert [s.name for s in runner.steps] == ["env-acl", "keygen-tunnel", "keygen-verb", "keygen-upload",
                                              "key-acl-tunnel", "key-acl-verb", "key-acl-upload"]
    for s in runner.steps[4:]:
        name = s.name.removeprefix("key-acl-")
        assert s.argv == ["icacls", str(keys / name), "/inheritance:r", "/grant:r", "alice:F"] and s.env == {}


def test_init_restricts_the_env_file_on_windows(tmp_path, windows):
    runner = FakeRunner()
    assert run(tmp_path, "init", runner=runner) == 0
    acl = runner.steps[0]
    assert acl.name == "env-acl" and acl.env == {}
    assert acl.argv == ["icacls", str(steps.env_file(tmp_path)), "/inheritance:r", "/grant:r", "alice:F"]


def test_init_reports_a_failed_env_acl(tmp_path, windows, capsys):
    runner = FakeRunner(fail={"env-acl": 5})
    assert run(tmp_path, "init", runner=runner) == 1
    assert [s.name for s in runner.steps] == ["env-acl"]
    assert "env-acl" in capsys.readouterr().err


def test_init_restricts_existing_keys_on_windows(tmp_path, windows):
    keys = tmp_path / "deploy" / "staging" / "state" / "keys"
    keys.mkdir(parents=True)
    for name in ("tunnel", "verb", "upload"):
        (keys / name).write_text("existing", encoding="utf-8")
    runner = FakeRunner()
    assert run(tmp_path, "init", runner=runner) == 0
    assert [s.name for s in runner.steps] == ["env-acl", "key-acl-tunnel", "key-acl-verb", "key-acl-upload"], \
        "an older state gets fixed too"


def test_key_acl_user_falls_back_to_getuser(tmp_path, windows, monkeypatch):
    monkeypatch.delenv("USERNAME")
    monkeypatch.setattr(staging.getpass, "getuser", lambda: "bob")
    runner = FakeRunner()
    assert run(tmp_path, "init", runner=runner) == 0
    assert runner.steps[-1].argv[-1] == "bob:F"


def test_no_key_acl_steps_on_posix(tmp_path, posix):
    runner = FakeRunner()
    assert run(tmp_path, "init", runner=runner) == 0
    assert not [s for s in runner.steps if "acl" in s.name]


def test_init_reports_a_failed_key_acl(tmp_path, windows, capsys):
    assert run(tmp_path, "init", runner=FakeRunner(fail={"key-acl-verb": 5})) == 1
    err = capsys.readouterr().err
    assert "key-acl-verb" in err and "Traceback" not in err


def test_ssh_config_port_follows_the_env_file(tmp_path):
    cfg = initialised(tmp_path)
    cfg.values["STAGING_SSH_PORT"] = "12999"
    assert all(line != "    Port 12222" for line in steps.ssh_config_block(cfg).splitlines())
    assert steps.ssh_config_block(cfg).count("    Port 12999") == 3


# -------------------------------------------------------------------------------------------------------------------- up

def initialised(tmp_path, *extra):
    assert run(tmp_path, "init", *extra) == 0
    return steps.load_config(steps.env_file(tmp_path), root=tmp_path)


def test_up_step_order(tmp_path):
    cfg = initialised(tmp_path)
    plan = steps.up_steps(cfg, first_provisioning=True)
    assert [s.name for s in plan] == ["build-backend", "build-migrate", "render-pgconf", "db-up", "provision-apply", "migrate",
                                      "provision-grants", "build-web", "stack-up", "edge-up", "host-up"]
    by = {s.name: s for s in plan}
    for name in ("render-pgconf", "provision-apply", "provision-grants"):
        assert by[name].env["MEMES_PROJECT_SUBNET"] == "172.31.13.0/24", name
    for name in ("provision-apply", "provision-grants"):
        assert by[name].env["MEMES_DB_CONTAINER"] == "memes-staging-it-db-1", name
    for key in PASSWORD_KEYS:
        assert by["provision-apply"].env[key] == cfg.values[key]
        assert key not in by["provision-grants"].env
        assert all(cfg.values[key] not in arg for s in plan for arg in s.argv), "a password never appears in an argument list"
    assert by["provision-apply"].argv[-2:] == ["apply", "it"] and by["provision-grants"].argv[-2:] == ["grants", "it"]
    assert by["render-pgconf"].argv[-3:] == ["render", "it", cfg.values["PGCONF_DIR"]]
    web = by["build-web"]
    assert web.argv[0] == "pnpm" and "build" in web.argv
    assert web.argv[web.argv.index("--outDir") + 1] == (tmp_path / "deploy" / "staging" / "state" / "web").as_posix()
    assert web.env["VITE_STAGE"] == "prod" and web.env["VITE_BACKEND_API_URL"] == ""
    assert web.env["VITE_ENV_NAME"] == "it"  # the tab title in index.html; unset, the placeholder ships as it is
    assert by["build-backend"].argv[:2] == ["docker", "build"] and "memes-backend:staging" in by["build-backend"].argv
    assert "memes-migrate:staging" in by["build-migrate"].argv
    assert by["migrate"].argv[-5:] == ["--profile", "ops", "run", "--rm", "migrate"]
    stack_up = by["stack-up"].argv
    assert stack_up[:4] == ["docker", "compose", "-p", "memes-staging-it"] and stack_up[-3:] == ["db", "backend", "metrics"]
    edge_up = by["edge-up"].argv
    assert edge_up[:4] == ["docker", "compose", "-p", "memes-staging-edge"]
    assert not any(arg.endswith("compose.lan.yaml") for arg in edge_up), "no LAN bind without --lan-ip"
    host_up = by["host-up"].argv
    assert host_up[:4] == ["docker", "compose", "-p", "memes-staging-it"]
    assert host_up[-5:] == ["up", "-d", "--build", "--wait", "host"]
    for s in plan:
        assert "memes-edge" not in s.argv and "memes-it" not in s.argv


def test_up_with_lan_ip_adds_the_lan_overlay(tmp_path):
    cfg = initialised(tmp_path, "--lan-ip", "192.168.1.50")
    edge_up = {s.name: s for s in steps.up_steps(cfg, first_provisioning=True)}["edge-up"].argv
    assert any(arg.endswith("deploy/staging/edge/compose.lan.yaml") for arg in edge_up)


def test_up_on_an_existing_database_takes_the_release_path(tmp_path):
    """Like the VPS release (sync.release all, then provision.sh grants): no provision-apply, whose roles file would grant on tables a
    pending migration has not created yet."""
    cfg = initialised(tmp_path)
    plan = steps.up_steps(cfg, first_provisioning=False)
    assert [s.name for s in plan] == ["build-backend", "build-migrate", "render-pgconf", "db-up", "migrate", "provision-grants",
                                      "build-web", "stack-up", "edge-up", "host-up"]
    for key in PASSWORD_KEYS:
        assert all(key not in s.env for s in plan), "no step of the release path takes a password"


def test_provision_probe_step_asks_the_db_container_as_the_bootstrap_superuser(tmp_path):
    cfg = initialised(tmp_path)
    probe = steps.provision_probe_step()
    assert probe.name == "provision-probe" and probe.env == {}
    assert probe.argv[:6] == ["docker", "exec", "-u", "postgres", "memes-staging-it-db-1", "sh"]
    assert probe.argv[6] == "-c" and len(probe.argv) == 8
    assert "memes_it" in probe.argv[7] and "alembic_version" in probe.argv[7]
    assert all(cfg.values[key] not in arg for key in PASSWORD_KEYS for arg in probe.argv)
    assert steps.PROBE_FIRST_PROVISIONING not in (0, 1, 2, 125, 126, 127)


def up_names(tmp_path, probe_code):
    initialised(tmp_path)
    runner = FakeRunner(fail={"provision-probe": probe_code})
    code = run(tmp_path, "up", runner=runner)
    return code, [s.name for s in runner.steps]


def test_up_on_a_new_database_provisions_first(tmp_path):
    code, names = up_names(tmp_path, steps.PROBE_FIRST_PROVISIONING)
    assert code == 0
    assert names == ["build-backend", "build-migrate", "render-pgconf", "db-up", "provision-probe", "provision-apply", "migrate",
                     "provision-grants", "build-web", "stack-up", "edge-up", "host-up", "export-ca"]


def test_up_on_an_existing_database_skips_provision_apply(tmp_path, capsys):
    code, names = up_names(tmp_path, 0)
    assert code == 0
    assert names == ["build-backend", "build-migrate", "render-pgconf", "db-up", "provision-probe", "migrate", "provision-grants",
                     "build-web", "stack-up", "edge-up", "host-up", "export-ca"]
    assert "existing database" in capsys.readouterr().out


@pytest.mark.parametrize("probe_code", [1, 2, 125, 127])
def test_up_stops_when_the_probe_cannot_tell(tmp_path, capsys, probe_code):
    """A probe that fails (container down, psql error) is neither answer: up stops instead of guessing a path."""
    code, names = up_names(tmp_path, probe_code)
    assert code == 1
    assert names[-1] == "provision-probe" and "provision-apply" not in names and "migrate" not in names
    err = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(err) == 1 and "step provision-probe failed" in err[0]


def test_up_runs_every_step_and_creates_the_state_tree(tmp_path):
    initialised(tmp_path)
    runner = FakeRunner()
    assert run(tmp_path, "up", runner=runner) == 0
    assert [s.name for s in runner.steps][-3:] == ["edge-up", "host-up", "export-ca"]
    state = tmp_path / "deploy" / "staging" / "state"
    assert not (state / "pgdata").exists(), "the Postgres data is a named volume, not a state directory"
    for sub in ("pgconf", "files/images", "files/work", "files/retired", "bug-reports", "contributions-inbox", "logs/backend",
                "logs/postgres", "logs/caddy", "web", "keys", "host-keys"):
        assert (state / sub).is_dir(), sub


def test_up_stops_at_first_failure_with_one_line(tmp_path, capsys):
    initialised(tmp_path)
    capsys.readouterr()
    runner = FakeRunner(fail={"db-up": 1})
    assert run(tmp_path, "up", runner=runner) == 1
    assert [s.name for s in runner.steps] == ["build-backend", "build-migrate", "render-pgconf", "db-up"]
    err = capsys.readouterr().err
    assert "staging: step db-up failed" in err
    assert len([line for line in err.splitlines() if line.strip()]) == 1
    assert "Traceback" not in err


def test_up_without_init_says_so(tmp_path, capsys):
    assert run(tmp_path, "up") == 2
    err = capsys.readouterr().err
    assert "init" in err and "Traceback" not in err


# ------------------------------------------------------------------------------------------------------------- export-ca

class FlakyRunner(FakeRunner):
    """Fails `export-ca` the first `failures` times (Caddy has not created its CA yet)."""

    def __init__(self, failures):
        super().__init__()
        self.failures = failures

    def run(self, step):
        self.steps.append(step)
        if step.name == "export-ca" and self.failures > 0:
            self.failures -= 1
            return 1
        return 0


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self):
        return self.now


def test_export_ca_copies_caddys_local_root_into_the_state_dir(tmp_path):
    cfg = initialised(tmp_path)
    step = steps.export_ca_step(cfg)
    assert step.name == "export-ca" and step.env == {}
    assert step.argv[:4] == ["docker", "compose", "-p", "memes-staging-edge"]
    assert step.argv[-3:] == ["cp", "caddy:/data/caddy/pki/authorities/local/root.crt",
                              (tmp_path / "deploy" / "staging" / "state" / "caddy-root.crt").as_posix()]
    assert step.argv[:-3] == steps.compose_edge(cfg), "the edge project's own compose files"


def test_export_ca_subcommand_runs_only_that_step(tmp_path, capsys):
    initialised(tmp_path)
    runner = FakeRunner()
    assert run(tmp_path, "export-ca", runner=runner) == 0
    assert [s.name for s in runner.steps] == ["export-ca"]
    assert "caddy-root.crt" in capsys.readouterr().out


def test_export_ca_retries_while_caddy_creates_its_ca(tmp_path):
    cfg = initialised(tmp_path)
    runner, clock = FlakyRunner(failures=3), FakeClock()
    assert staging.export_ca(cfg, runner, sleep=clock.sleep, clock=clock) == 0
    assert [s.name for s in runner.steps] == ["export-ca"] * 4
    assert clock.sleeps == [steps.EXPORT_CA_INTERVAL_S] * 3


def test_export_ca_gives_up_after_30_seconds_with_one_line(tmp_path, capsys):
    cfg = initialised(tmp_path)
    capsys.readouterr()
    runner, clock = FlakyRunner(failures=1000), FakeClock()
    assert staging.export_ca(cfg, runner, sleep=clock.sleep, clock=clock) == 1
    assert 30.0 <= clock.now <= 30.0 + steps.EXPORT_CA_INTERVAL_S
    assert len(runner.steps) == int(30.0 / steps.EXPORT_CA_INTERVAL_S) + 1
    err = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(err) == 1 and "export-ca" in err[0] and "Traceback" not in err[0]


def test_up_fails_when_export_ca_fails(tmp_path, monkeypatch):
    initialised(tmp_path)
    clock = FakeClock()
    monkeypatch.setattr(staging, "_sleep", clock.sleep)
    monkeypatch.setattr(staging, "_clock", clock)
    runner = FlakyRunner(failures=1000)
    assert run(tmp_path, "up", runner=runner) == 1
    assert runner.steps[-1].name == "export-ca"


def test_real_runner_reports_a_missing_program_without_a_traceback(capsys):
    step = steps.Step("probe", ["memes-staging-no-such-program-xyz"], {})
    assert staging.SubprocessRunner(strip=()).run(step) == 127
    assert "Traceback" not in capsys.readouterr().err


def test_real_runner_drops_inherited_values_of_the_env_file(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://live")
    monkeypatch.setenv("UNRELATED", "kept")
    env = staging.SubprocessRunner(strip={"DATABASE_URL"}).environment(steps.Step("x", ["x"], {"VITE_STAGE": "prod"}))
    assert "DATABASE_URL" not in env and env["UNRELATED"] == "kept" and env["VITE_STAGE"] == "prod"


# ------------------------------------------------------------------------------------------------------------ down/reset

def test_down_and_reset_targets(tmp_path, capsys):
    initialised(tmp_path)
    runner = FakeRunner()
    assert run(tmp_path, "down", runner=runner) == 0
    assert [s.name for s in runner.steps] == ["edge-down", "stack-down"]
    for s, project in zip(runner.steps, ("memes-staging-edge", "memes-staging-it")):
        assert s.argv[:4] == ["docker", "compose", "-p", project] and s.argv[-1] == "down" and "-v" not in s.argv
    # the host service is part of the stack project: its down names the overlay that defines it, with no service filter
    stack_down = runner.steps[1].argv
    assert (tmp_path / "deploy" / "staging" / "compose.staging.yaml").as_posix() in stack_down
    assert "host" not in stack_down and stack_down[-1] == "down"

    state = tmp_path / "deploy" / "staging" / "state"
    (state / "pgdata").mkdir(parents=True)
    env_path = steps.env_file(tmp_path)

    refused = FakeRunner()
    assert run(tmp_path, "reset", runner=refused, confirm=lambda prompt: "yes") == 1
    assert refused.steps == [] and state.exists() and env_path.exists()
    assert "reset staging" in capsys.readouterr().err

    runner = FakeRunner()
    assert run(tmp_path, "reset", runner=runner, confirm=lambda prompt: "reset staging") == 0
    assert [s.name for s in runner.steps] == ["edge-down", "stack-down"]
    for s in runner.steps:
        assert s.argv[-2:] == ["down", "-v"]
    assert not state.exists() and not env_path.exists()


def test_reset_keeps_files_when_compose_down_fails(tmp_path, capsys):
    initialised(tmp_path)
    runner = FakeRunner(fail={"stack-down": 1})
    assert run(tmp_path, "reset", runner=runner, confirm=lambda prompt: "reset staging") == 1
    assert steps.env_file(tmp_path).exists(), "the env file stays so that down can be retried"
    assert "staging: step stack-down failed" in capsys.readouterr().err


def test_down_runs_both_projects_even_if_one_fails(tmp_path):
    initialised(tmp_path)
    runner = FakeRunner(fail={"edge-down": 1})
    assert run(tmp_path, "down", runner=runner) == 1
    assert [s.name for s in runner.steps] == ["edge-down", "stack-down"]


def test_status_lists_both_projects_and_no_secret(tmp_path, capsys):
    cfg = initialised(tmp_path)
    runner = FakeRunner()
    assert run(tmp_path, "status", runner=runner) == 0
    assert [s.name for s in runner.steps] == ["stack-status", "edge-status"]
    out = capsys.readouterr().out
    assert "https://localhost:18443" in out
    for key in PASSWORD_KEYS + ("POSTGRES_PASSWORD",):
        assert cfg.values[key] not in out


@pytest.mark.parametrize("git_at", ["cmd/git.exe", "bin/git.exe", "mingw64/bin/git.exe"])
def test_git_bash_is_found_wherever_git_on_the_path_lives(tmp_path, monkeypatch, git_at):
    """Started from Git Bash, `git` is mingw64/bin/git.exe; falling back to plain `bash` there picks up WSL's."""
    from tools import staging

    root = tmp_path / "Git"
    for name in (git_at, "bin/bash.exe"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"")
    monkeypatch.setattr(staging.shutil, "which", lambda cmd: str(root / git_at) if cmd == "git" else None)
    assert staging.git_bash() == (root / "bin" / "bash.exe").as_posix()
