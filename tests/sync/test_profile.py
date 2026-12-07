"""`--profile staging` of the sync tools (A0 task 1): the staging overlay, the staging secret and dev files, and the guards that keep
a staging run off the live dev databases and the real VPS. Temporary roots and a fake ssh resolver only: no database, no ssh."""
import argparse
import shutil
from pathlib import Path

import pytest

from sync import config, connect
from sync.config import ConfigError, check_profile_targets, load_secrets, load_settings

REPO = Path(config.__file__).resolve().parents[1]

OVERLAY = """\
sync:
  state_dir: Storage/sync-state/staging-{env}
  dev:
    database: ocrdb_it_staging
  prod:
    database: memes_it
    writer_role: memes_it_sync_w
    reader_role: memes_it_sync_r
    ssh_alias: memes-staging-it
    gate_alias: memes-staging-it-sync
    upload_alias: memes-staging-it-up
    local_port: 17436
    pg_host: 127.0.0.1
    pg_port: 6436
    api_url: https://localhost:18443
  pull:
    bug_reports:
      dev_dir: deploy/staging/state/dev-bug-reports
    contribution_inbox:
      dev_dir: deploy/staging/state/dev-contributions-inbox
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    env_dir = tmp_path / "environments"
    env_dir.mkdir()
    for name in ("settings.yaml", "settings.it.yaml"):  # tracked files: the real values, so the merge order is tested for real
        shutil.copy(REPO / "environments" / name, env_dir / name)
    _write(tmp_path / "deploy" / "staging" / "sync.it.yaml", OVERLAY)
    _write(env_dir / ".env.it.sync", "SYNC_WRITER_PASSWORD=live-pw\nSYNC_READER_PASSWORD=live-r\n")
    _write(env_dir / ".env.it.staging.sync", "SYNC_WRITER_PASSWORD=staging-pw\nSYNC_READER_PASSWORD=staging-r\n")
    _write(env_dir / ".env.it", "APP_ENV=it\nDATABASE_URL=postgresql+asyncpg://u:p@localhost:5432/ocrdb_it\n"
                                "DATABASE_URL_READONLY=postgresql://r:p@localhost:5432/ocrdb_it\n")
    _write(env_dir / ".env.it.staging", "APP_ENV=it\nDATABASE_URL=postgresql+asyncpg://u:p@localhost:5432/ocrdb_it_staging\n"
                                        "DATABASE_URL_READONLY=postgresql://r:p@localhost:5432/ocrdb_it_staging\nBASE_PATH=/tmp/x\n")
    monkeypatch.setattr(config, "_git_tracks", lambda p, c: False)
    monkeypatch.setattr(config, "other_accounts_can_read", lambda p: [])
    return tmp_path


def ssh_g(host: str, **extra: str) -> str:
    """What `ssh -G <alias>` prints (the fake resolver returns the whole output, as the real one does)."""
    lines = ["user me", f"hostname {host}", "port 12222", "proxycommand none"] + [f"{k} {v}" for k, v in extra.items()]
    return "\n".join(lines) + "\n"


def local(alias: str) -> str:
    return ssh_g("127.0.0.1")


# ------------------------------------------------------------------------------------------------ settings and secrets

def test_no_profile_ignores_staging_files(tmp_root):
    s = load_settings("it", root=tmp_root)
    assert s.profile is None and s.get("prod.ssh_alias") == "memes-prod-it"
    assert s.state_dir == tmp_root / "Storage" / "sync-state" / "it"


def test_staging_profile_overlays_last(tmp_root):
    s = load_settings("it", root=tmp_root, profile="staging")
    assert s.profile == "staging"
    assert s.get("prod.ssh_alias") == "memes-staging-it" and s.get("prod.local_port") == 17436
    assert s.get("dev.database") == "ocrdb_it_staging" and s.get("prod.api_url") == "https://localhost:18443"
    assert s.get("tunnel.connect_timeout_s") == 20  # untouched keys still come from settings.yaml
    assert s.state_dir == tmp_root / "Storage" / "sync-state" / "staging-it"


def test_unknown_profile_rejected(tmp_root):
    with pytest.raises(ConfigError):
        load_settings("it", root=tmp_root, profile="prod")


def test_missing_overlay_file_rejected(tmp_root):
    with pytest.raises(ConfigError, match="sync.metal.yaml"):
        load_settings("metal", root=tmp_root, profile="staging")


def test_staging_secrets_file_name(tmp_root):
    assert load_secrets("it", root=tmp_root, profile="staging")["SYNC_WRITER_PASSWORD"] == "staging-pw"
    assert load_secrets("it", root=tmp_root)["SYNC_WRITER_PASSWORD"] == "live-pw"


def test_staging_dev_urls_come_from_the_staging_file(tmp_root, monkeypatch):
    for key in ("APP_ENV", "DATABASE_URL", "DATABASE_URL_READONLY", "BASE_PATH"):
        monkeypatch.delenv(key, raising=False)
    urls = connect.load_dev_urls("it", base_dir=tmp_root / "environments", profile="staging")
    assert urls.rw.endswith("/ocrdb_it_staging") and urls.ro.endswith("/ocrdb_it_staging")


def test_staging_dev_urls_never_fall_back_to_the_shell(tmp_root, monkeypatch):
    # values of a live environment loaded earlier in the process; the staging file sets only DATABASE_URL
    monkeypatch.setenv("APP_ENV", "general")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/ocrdb")
    monkeypatch.setenv("DATABASE_URL_READONLY", "postgresql://r:p@localhost/ocrdb")
    monkeypatch.setenv("BASE_PATH", "/live/images")
    _write(tmp_root / "environments" / ".env.it.staging", "DATABASE_URL=postgresql://u:p@localhost:5432/ocrdb_it_staging\n")
    urls = connect.load_dev_urls("it", base_dir=tmp_root / "environments", profile="staging")
    import os

    assert urls.rw.endswith("/ocrdb_it_staging") and urls.ro is None and urls.app_env is None
    assert "BASE_PATH" not in os.environ


def test_prod_connection_takes_the_staging_secrets(tmp_root):
    from tests.sync.test_connect import FakeRaw

    seen = {}

    def connector(**kw):
        seen.update(kw)
        return FakeRaw()

    s = load_settings("it", root=tmp_root, profile="staging")
    connect.prod_reader(s, connector=connector)
    assert seen["password"] == "staging-r" and seen["port"] == 17436


# ------------------------------------------------------------------------------------------------ guards

def test_staging_targets_pass(tmp_root):
    check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


@pytest.mark.parametrize("alias,host,ok", [
    ("memes-staging-it", "127.0.0.1", True), ("memes-staging-it", "localhost", True),
    ("memes-prod-it", "127.0.0.1", False), ("memes-staging-it", "203.0.113.5", False)])
def test_targets_must_be_local_staging_aliases(tmp_root, alias, host, ok):
    _write(tmp_root / "deploy" / "staging" / "sync.it.yaml", OVERLAY.replace("ssh_alias: memes-staging-it", f"ssh_alias: {alias}"))
    s = load_settings("it", root=tmp_root, profile="staging")
    if ok:
        check_profile_targets(s, ssh_resolver=lambda a: ssh_g(host))
    else:
        with pytest.raises(ConfigError) as info:
            check_profile_targets(s, ssh_resolver=lambda a: ssh_g(host))
        assert info.value.exit_code == 2


@pytest.mark.parametrize("extra", [{"proxyjump": "bastion"}, {"proxycommand": "ssh -W %h:%p jump.example"},
                                   {"ProxyJump": "me@203.0.113.5:22"}])
def test_targets_must_not_go_through_a_proxy(tmp_root, extra):
    """`hostname 127.0.0.1` with a ProxyJump/ProxyCommand would still connect elsewhere: refused."""
    s = load_settings("it", root=tmp_root, profile="staging")
    with pytest.raises(ConfigError, match="proxy") as info:
        check_profile_targets(s, ssh_resolver=lambda a: ssh_g("127.0.0.1", **extra))
    assert info.value.exit_code == 2


def test_proxy_none_passes(tmp_root):
    s = load_settings("it", root=tmp_root, profile="staging")
    check_profile_targets(s, ssh_resolver=lambda a: ssh_g("127.0.0.1", proxyjump="none"))


def test_api_url_must_be_local(tmp_root):
    _write(tmp_root / "deploy" / "staging" / "sync.it.yaml", OVERLAY.replace("https://localhost:18443", "https://memes.example.org"))
    with pytest.raises(ConfigError, match="api_url"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


def test_dev_database_must_differ_from_live(tmp_root):
    _write(tmp_root / "environments" / ".env.it", "DATABASE_URL=postgresql+asyncpg://u:p@localhost:5432/ocrdb_it_staging\n")
    with pytest.raises(ConfigError, match="live dev database"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


def test_dev_database_must_differ_from_every_live_environment(tmp_root):
    _write(tmp_root / "environments" / ".env.general", "DATABASE_URL_READONLY=postgresql://r:p@localhost:5432/ocrdb_it_staging\n")
    with pytest.raises(ConfigError, match="live dev database"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


def test_staging_dev_file_must_name_the_staging_database(tmp_root):
    _write(tmp_root / "environments" / ".env.it.staging", "DATABASE_URL=postgresql+asyncpg://u:p@localhost:5432/ocrdb_it\n")
    with pytest.raises(ConfigError, match="DATABASE_URL") as info:
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)
    assert "u:p" not in str(info.value)  # never the URL itself


@pytest.mark.parametrize("content", ["APP_ENV=it\n", "DATABASE_URL=\n"])
def test_staging_dev_file_naming_no_database_is_refused(tmp_root, content):
    _write(tmp_root / "environments" / ".env.it.staging", content)
    with pytest.raises(ConfigError, match="must name sync.dev.database") as info:
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)
    assert info.value.exit_code == 2


def test_missing_staging_dev_file_is_refused(tmp_root):
    (tmp_root / "environments" / ".env.it.staging").unlink()
    with pytest.raises(ConfigError, match="must name sync.dev.database"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


def test_warns_when_no_live_env_file_exists(tmp_root):
    (tmp_root / "environments" / ".env.it").unlink()
    with pytest.warns(UserWarning, match="live-database guard could not run") as rec:
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)
    text = "".join(str(w.message) for w in rec)
    assert "environments/.env.metal" in text and "environments/.env.it" in text and "ocrdb" not in text


def test_no_warning_when_a_live_env_file_exists(tmp_root, recwarn):
    check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)
    assert not [w for w in recwarn if "live-database guard" in str(w.message)]


@pytest.mark.parametrize("port", [16432, 16434, 16436])
def test_live_tunnel_ports_refused(tmp_root, port):
    _write(tmp_root / "deploy" / "staging" / "sync.it.yaml", OVERLAY.replace("local_port: 17436", f"local_port: {port}"))
    with pytest.raises(ConfigError, match="live tunnel port") as info:
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)
    assert info.value.exit_code == 2


def test_state_dir_must_differ_from_live(tmp_root):
    _write(tmp_root / "deploy" / "staging" / "sync.it.yaml", OVERLAY.replace("staging-{env}", "{env}"))
    with pytest.raises(ConfigError, match="state_dir"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


def test_missing_overlay_key_exits_2(tmp_root):
    _write(tmp_root / "deploy" / "staging" / "sync.it.yaml", OVERLAY.replace("    ssh_alias: memes-staging-it\n", ""))
    s = load_settings("it", root=tmp_root, profile="staging")
    with pytest.raises(ConfigError, match="sync.prod.ssh_alias") as info:
        check_profile_targets(s, ssh_resolver=local)
    assert info.value.exit_code == 2


def test_no_profile_is_not_checked(tmp_root):
    with pytest.raises(ConfigError, match="no profile"):
        check_profile_targets(load_settings("it", root=tmp_root), ssh_resolver=local)


def test_resolve_ssh_hostname_reads_the_hostname_line(monkeypatch):
    calls = []

    class Done:
        returncode = 0
        stdout = "user me\nhostname 127.0.0.1\nport 12222\n"

    def run(cmd, **kw):
        calls.append(cmd)
        return Done()

    monkeypatch.setattr(config.subprocess, "run", run)
    assert config.resolve_ssh_hostname("memes-staging-it", ssh_bin="ssh-x") == "127.0.0.1"
    assert calls == [["ssh-x", "-G", "memes-staging-it"]]


# ------------------------------------------------------------------------------------------------ command lines

def _parsers():
    from sync import doctor, fetch_backup, obs_tunnel
    from sync.files import promote as files_promote
    from sync.promote import cli as promote_cli
    from sync.pull import cli as pull_cli
    from sync.run import cli as run_cli
    from sync.verify import cli as verify_cli

    return {
        "doctor": (doctor.build_parser(), ["--env", "it"]),
        "fetch_backup": (fetch_backup.build_parser(), ["--env", "it"]),
        "files": (files_promote.build_parser(), ["promote", "--env", "it"]),
        "obs_tunnel": (obs_tunnel.build_parser(), []),
        "promote": (promote_cli.build_parser(), ["--env", "it"]),
        "pull": (pull_cli.build_parser(), ["--env", "it"]),
        "run": (run_cli.build_parser(), ["--env", "it"]),
        "verify": (verify_cli.build_parser(), ["--env", "it"]),
    }


def test_every_sync_cli_accepts_profile():
    for name, (parser, base) in _parsers().items():
        assert parser.parse_args(base).profile is None, name
        assert parser.parse_args(base + ["--profile", "staging"]).profile == "staging", name
        with pytest.raises(SystemExit):
            parser.parse_args(base + ["--profile", "prod"])


def test_add_profile_argument():
    p = argparse.ArgumentParser()
    config.add_profile_argument(p)
    assert p.parse_args([]).profile is None
    assert config.PROFILES == ("staging",)


def test_obs_tunnel_refuses_staging_profile(capsys, monkeypatch):
    from sync import obs_tunnel

    monkeypatch.setattr(obs_tunnel, "start", lambda *a, **k: pytest.fail("must not start a tunnel"))
    assert obs_tunnel.main(["--profile", "staging"]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "staging" in err


def test_cli_with_profile_checks_targets_before_opening_anything(tmp_root, monkeypatch):
    from sync import doctor

    monkeypatch.setattr(config, "REPO_ROOT", tmp_root)
    calls = []

    class Remote:  # `ssh -G` says the alias points at a public address
        returncode = 0
        stdout = "hostname 203.0.113.5\n"

    monkeypatch.setattr(config.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Remote())
    monkeypatch.setattr(connect, "open_session", lambda *a, **k: pytest.fail("must not open a session"))
    assert doctor.main(["--env", "it", "--profile", "staging"]) == 2
    ssh_bin = load_settings("it", root=tmp_root, profile="staging").get("ssh_bin")
    assert calls and calls[0] == [ssh_bin, "-G", "memes-staging-it"]  # the configured ssh binary


def test_apply_commands_keep_the_profile():
    from sync.promote import cli as promote_cli
    from sync.pull import cli as pull_cli
    from sync.run import cli as run_cli

    for mod in (promote_cli, pull_cli, run_cli):
        args = mod.build_parser().parse_args(["--env", "it", "--profile", "staging"])
        assert mod.apply_flags(args)[:2] == ["--profile", "staging"], mod.__name__
        assert "--profile" not in mod.apply_flags(mod.build_parser().parse_args(["--env", "it"]))
    args = run_cli.build_parser().parse_args(["--env", "it", "--profile", "staging"])
    for step in ("pull", "files", "data"):
        argv = run_cli.child_argv(step, args, "20261203T000000Z-abcdef01", False)
        assert argv[argv.index("--profile") + 1] == "staging", step


def test_promote_verify_hint_keeps_the_profile():
    from sync.promote import verify as verify_mod

    res = verify_mod.VerifyResult(run_id="r", error="no_tunnel")
    assert "`python -m sync.promote --env <env> --profile staging --verify-only`" in verify_mod.summary(res, ["--profile", "staging"])[0]
    assert "`python -m sync.promote --env <env> --verify-only`" in verify_mod.summary(res)[0]


# ------------------------------------------------------------------------------------------------ --live-env-dir (E1)

def _live_dir(tmp_path, name="main-checkout-envs", **files):
    """A stand-in for <main checkout>/environments: fake live env files only."""
    folder = tmp_path / name
    folder.mkdir()
    for env, db in files.items():
        _write(folder / f".env.{env}", f"DATABASE_URL=postgresql+asyncpg://u:p@localhost:5432/{db}\n")
    return folder


def test_guard_reads_the_live_env_dir(tmp_root):
    (tmp_root / "environments" / ".env.it").unlink()  # a worktree: no live env file of its own
    live = _live_dir(tmp_root, it="ocrdb_it", general="ocrdb_it_staging")
    with pytest.raises(ConfigError, match="live dev database") as info:
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local, live_env_dir=live)
    assert ".env.general" in str(info.value) and "u:p" not in str(info.value)


def test_guard_with_a_clean_live_env_dir_passes_without_warning(tmp_root, recwarn):
    (tmp_root / "environments" / ".env.it").unlink()
    live = _live_dir(tmp_root, it="ocrdb_it", metal="ocrdb", general="ocrdb_general")
    check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local, live_env_dir=live)
    assert not [w for w in recwarn if "live-database guard" in str(w.message)]


def test_guard_ignores_the_repo_env_files_when_a_live_env_dir_is_given(tmp_root):
    # the repo's own .env.it names the staging database (would trip); the given directory is what counts
    _write(tmp_root / "environments" / ".env.it", "DATABASE_URL=postgresql+asyncpg://u:p@localhost:5432/ocrdb_it_staging\n")
    live = _live_dir(tmp_root, it="ocrdb_it")
    check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local, live_env_dir=live)


def test_guard_refuses_a_missing_live_env_dir(tmp_root):
    with pytest.raises(ConfigError, match="live-env-dir") as info:
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local,
                              live_env_dir=tmp_root / "nope")
    assert info.value.exit_code == 2


def test_guard_refuses_a_live_env_dir_without_the_env_file(tmp_root, recwarn):
    # the checkout root given instead of its environments/ folder: holds no .env.it, so the guard could not run; refused, not a warning
    with pytest.raises(ConfigError, match=r"holds no \.env\.it") as info:
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local, live_env_dir=tmp_root)
    assert info.value.exit_code == 2 and tmp_root.as_posix() in str(info.value)
    assert not [w for w in recwarn if "live-database guard" in str(w.message)]


def test_guard_refuses_a_live_env_dir_with_only_other_env_files(tmp_root):
    live = _live_dir(tmp_root, metal="ocrdb", general="ocrdb_general")  # no .env.it for --env it
    with pytest.raises(ConfigError, match=r"holds no \.env\.it"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local, live_env_dir=live)


def test_live_env_dir_without_profile_is_refused(tmp_root, monkeypatch):
    monkeypatch.setattr(config, "REPO_ROOT", tmp_root)
    with pytest.raises(ConfigError, match="--live-env-dir") as info:
        config.load_cli_settings("it", None, live_env_dir=str(tmp_root / "environments"))
    assert info.value.exit_code == 2


def test_cli_refuses_live_env_dir_without_profile(tmp_root, monkeypatch, capsys):
    from sync import doctor

    monkeypatch.setattr(config, "REPO_ROOT", tmp_root)
    monkeypatch.setattr(connect, "open_session", lambda *a, **k: pytest.fail("must not open a session"))
    assert doctor.main(["--env", "it", "--live-env-dir", str(tmp_root / "environments")]) == 2
    assert "--live-env-dir" in capsys.readouterr().err


def test_obs_tunnel_refuses_live_env_dir(capsys, monkeypatch, tmp_path):
    from sync import obs_tunnel

    monkeypatch.setattr(obs_tunnel, "start", lambda *a, **k: pytest.fail("must not start a tunnel"))
    assert obs_tunnel.main(["--live-env-dir", str(tmp_path)]) == 2


def test_cli_threads_the_live_env_dir_into_the_guard(tmp_root, monkeypatch):
    from sync import doctor

    (tmp_root / "environments" / ".env.it").unlink()
    live = _live_dir(tmp_root, it="ocrdb_it_staging")  # trips the guard: proves the directory was read

    class Local:
        returncode = 0
        stdout = "hostname 127.0.0.1\n"

    monkeypatch.setattr(config, "REPO_ROOT", tmp_root)
    monkeypatch.setattr(config.subprocess, "run", lambda cmd, **kw: Local())
    monkeypatch.setattr(connect, "open_session", lambda *a, **k: pytest.fail("must not open a session"))
    with pytest.raises(ConfigError, match="live dev database"):
        config.load_cli_settings("it", "staging", live_env_dir=str(live))
    assert doctor.main(["--env", "it", "--profile", "staging", "--live-env-dir", str(live)]) == 2


def test_every_sync_cli_accepts_live_env_dir(tmp_path):
    envs = (tmp_path / "envs").as_posix()
    for name, (parser, base) in _parsers().items():
        assert parser.parse_args(base).live_env_dir is None, name
        assert parser.parse_args(base + ["--profile", "staging", "--live-env-dir", envs]).live_env_dir == envs, name


def test_profile_flags_carry_the_live_env_dir(tmp_path):
    p = argparse.ArgumentParser()
    config.add_profile_argument(p)
    envs = (tmp_path / "envs").as_posix()
    assert config.profile_flags(p.parse_args(["--profile", "staging", "--live-env-dir", envs])) == \
        ["--profile", "staging", "--live-env-dir", envs]
    assert config.profile_flags(p.parse_args(["--profile", "staging"])) == ["--profile", "staging"]


def test_a_relative_live_env_dir_is_made_absolute_once(tmp_path, monkeypatch):
    """Printed apply/resume commands must stay right when re-run from another directory: the relative DIR is resolved at parse time."""
    from sync.run import cli as run_cli

    monkeypatch.chdir(tmp_path)
    args = run_cli.build_parser().parse_args(["--env", "it", "--profile", "staging", "--live-env-dir", "main/environments"])
    expected = (tmp_path / "main" / "environments").as_posix()
    assert args.live_env_dir == expected and Path(expected).is_absolute()
    assert run_cli.apply_flags(args)[:4] == ["--profile", "staging", "--live-env-dir", expected]
    argv = run_cli.child_argv("pull", args, "20261203T000000Z-abcdef01", False)
    assert argv[argv.index("--live-env-dir") + 1] == expected


def test_apply_commands_and_children_keep_the_live_env_dir(tmp_path):
    from sync.promote import cli as promote_cli
    from sync.pull import cli as pull_cli
    from sync.run import cli as run_cli

    envs = (tmp_path / "envs").as_posix()
    extra = ["--profile", "staging", "--live-env-dir", envs]
    for mod in (promote_cli, pull_cli, run_cli):
        args = mod.build_parser().parse_args(["--env", "it", *extra])
        assert mod.apply_flags(args)[:4] == extra, mod.__name__
    args = run_cli.build_parser().parse_args(["--env", "it", *extra])
    for step in ("pull", "files", "data"):
        argv = run_cli.child_argv(step, args, "20261203T000000Z-abcdef01", False)
        assert argv[argv.index("--live-env-dir") + 1] == envs, step


# ------------------------------------------------------------------------------------------------ printed commands with a path (E1 round 2)

WIN_DIR = "H:/x/y/environments"
SPACE_DIR = "/srv/main checkout/environments"
HASH = "ab" * 32


def _printed(path: str) -> str:
    """How the parsed (absolute) DIR shows in a printed command: double-quoted when it holds a space."""
    value = config.absolute_dir(path)
    return f'"{value}"' if " " in value else value


@pytest.mark.parametrize("path", [WIN_DIR, SPACE_DIR])
def test_apply_commands_of_every_tool_print_the_live_env_dir(path):
    from sync.files import promote as files_promote
    from sync.promote import cli as promote_cli
    from sync.pull import cli as pull_cli
    from sync.run import cli as run_cli
    from sync import report

    extra = ["--profile", "staging", "--live-env-dir", path]
    builders = [("sync.pull", pull_cli.apply_flags(pull_cli.build_parser().parse_args(["--env", "it", *extra]))),
                ("sync.promote", promote_cli.apply_flags(promote_cli.build_parser().parse_args(["--env", "it", *extra]))),
                ("sync.files promote", files_promote._apply_flags(files_promote.build_parser().parse_args(["promote", "--env", "it", *extra]))),
                ("sync.run", run_cli.apply_flags(run_cli.build_parser().parse_args(["--env", "it", *extra])))]
    for tool, flags in builders:
        command = report.apply_command(tool, "it", HASH, flags)
        assert f"--profile staging --live-env-dir {_printed(path)} " in command, tool
        assert command.endswith(f"--apply --plan-hash {HASH}"), tool
    doc = report.combined_document("it", "20261203T000000Z-abcdef01", [], flags=builders[-1][1])
    assert doc.apply_command is None or f"--live-env-dir {_printed(path)}" in doc.apply_command


@pytest.mark.parametrize("path", ["H:/x;rm -rf /", "$HOME/env", 'a"b', "x&y"])
def test_a_live_env_dir_a_command_cannot_print_is_refused_at_parse_time(path, capsys):
    """The same rule as the printed commands (report.command_tokens): refused by argparse (exit 2) before anything runs, not by the
    report printer after a dry run."""
    from sync.run import cli as run_cli

    with pytest.raises(SystemExit) as info:
        run_cli.build_parser().parse_args(["--env", "it", "--profile", "staging", "--live-env-dir", path])
    assert info.value.code == 2
    assert "--live-env-dir" in capsys.readouterr().err


def test_a_path_with_a_space_is_quoted_and_a_windows_path_is_not():
    from sync import report

    assert report.command_tokens(["--live-env-dir", "H:/x/y/environments"]) == ["--live-env-dir", "H:/x/y/environments"]
    assert report.command_tokens(["--live-env-dir", "C:\\a b\\env"]) == ["--live-env-dir", '"C:\\a b\\env"']
    assert report.command_tokens(["--live-env-dir", SPACE_DIR]) == ["--live-env-dir", f'"{SPACE_DIR}"']


@pytest.mark.parametrize("tokens", [
    ["--live-env-dir", "H:/x;rm -rf /"], ["--live-env-dir", "$HOME/env"], ["--live-env-dir", 'a"b'],
    ["--only", "H:/x/y"], ["--only", "a b"], ["H:/x/y"]])
def test_the_generic_rule_stays_strict(tokens):
    from sync import report

    with pytest.raises(report.ReportError):
        report.command_tokens(tokens)
    with pytest.raises(report.ReportError):
        report.apply_command("sync.run", "it", HASH, tokens)


@pytest.mark.parametrize("path", [WIN_DIR, SPACE_DIR])
def test_promote_verify_hint_prints_the_live_env_dir(path):
    from sync.promote import verify as verify_mod

    flags = ["--profile", "staging", "--live-env-dir", config.absolute_dir(path)]
    line = verify_mod.summary(verify_mod.VerifyResult(run_id="r", error="no_tunnel"), flags)[0]
    assert f"--profile staging --live-env-dir {_printed(path)} --verify-only`" in line


# ------------------------------------------------------------------------------------------------ dev writes stay staging-local (final review I1)

def test_overlay_without_a_bug_report_dir_is_refused(tmp_root):
    _write(tmp_root / "deploy" / "staging" / "sync.it.yaml",
           OVERLAY.replace("      dev_dir: deploy/staging/state/dev-bug-reports\n", "      max_files: 5\n"))
    with pytest.raises(ConfigError, match="sync.pull.bug_reports.dev_dir"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


def test_staging_bug_report_dir_is_the_overlay_one_never_the_shell(tmp_root, monkeypatch):
    from sync.pull import bugreports

    monkeypatch.setenv("BUG_REPORTS_PATH", "/live/bug_reports")
    monkeypatch.setenv("BASE_PATH", "/live/images")
    s = load_settings("it", root=tmp_root, profile="staging")
    got = bugreports.dev_dir(s)
    assert got == tmp_root / "deploy" / "staging" / "state" / "dev-bug-reports"
    assert not got.is_relative_to("/live/images") and got != Path("/live/bug_reports")


def test_staging_bug_report_dir_without_the_key_never_falls_back_to_the_shell(tmp_root, monkeypatch):
    from sync.config import PreconditionError
    from sync.pull import bugreports

    monkeypatch.setenv("BUG_REPORTS_PATH", "/live/bug_reports")
    monkeypatch.setenv("BASE_PATH", "/live/images")
    s = config.SyncSettings("it", {"state_dir": "x"}, root=tmp_root, profile="staging")
    with pytest.raises(PreconditionError, match="dev_dir"):
        bugreports.dev_dir(s)


def test_staging_bug_report_dir_under_the_base_path_is_refused(tmp_root, monkeypatch):
    from sync.config import PreconditionError
    from sync.pull import bugreports

    base = tmp_root / "live-images"
    monkeypatch.setenv("BASE_PATH", str(base))
    s = config.SyncSettings("it", {"pull": {"bug_reports": {"dev_dir": str(base / "bug_reports")}}}, root=tmp_root, profile="staging")
    with pytest.raises(PreconditionError, match="BASE_PATH"):
        bugreports.dev_dir(s)


@pytest.mark.parametrize("env_file", [".env.it.staging", ".env.it", ".env.general"])
def test_guard_refuses_a_bug_report_dir_under_a_base_path(tmp_root, env_file):
    base = (tmp_root / "live-images").as_posix()
    path = tmp_root / "environments" / env_file
    old = path.read_text(encoding="utf-8").replace("BASE_PATH=/tmp/x\n", "") if path.exists() else ""
    _write(path, old + f"BASE_PATH={base}\n")
    _write(tmp_root / "deploy" / "staging" / "sync.it.yaml",
           OVERLAY.replace("deploy/staging/state/dev-bug-reports", f"{base}/bug_reports"))
    with pytest.raises(ConfigError, match="bug_reports.dev_dir"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


def test_overlay_without_a_contribution_inbox_dir_is_refused(tmp_root):
    _write(tmp_root / "deploy" / "staging" / "sync.it.yaml",
           OVERLAY.replace("      dev_dir: deploy/staging/state/dev-contributions-inbox\n", "      max_files: 5\n"))
    with pytest.raises(ConfigError, match="sync.pull.contribution_inbox.dev_dir"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


@pytest.mark.parametrize("env_file", [".env.it.staging", ".env.it", ".env.general"])
@pytest.mark.parametrize("key,target", [("PATH_INGESTION_SOURCE", "{v}"), ("PATH_INGESTION_SOURCE", "{v}/sub"), ("BASE_PATH", "{v}/inbox"),
                                        ("PATH_INGESTION_SOURCE", "{parent}")])
def test_guard_refuses_a_contribution_inbox_dir_that_overlaps_a_live_inbox_or_library(tmp_root, env_file, key, target):
    value = (tmp_root / "live" / "inbox").as_posix()
    path = tmp_root / "environments" / env_file
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    _write(path, old + f"{key}={value}\n")
    _write(tmp_root / "deploy" / "staging" / "sync.it.yaml",
           OVERLAY.replace("deploy/staging/state/dev-contributions-inbox", target.format(v=value, parent=(tmp_root / "live").as_posix())))
    with pytest.raises(ConfigError, match="contribution_inbox.dev_dir"):
        check_profile_targets(load_settings("it", root=tmp_root, profile="staging"), ssh_resolver=local)


def test_profile_clears_the_shell_paths(tmp_root, monkeypatch):
    import os

    monkeypatch.setenv("BUG_REPORTS_PATH", "/live/bug_reports")
    monkeypatch.setenv("PATH_INGESTION_SOURCE", "/live/inbox")
    connect.load_dev_urls("it", base_dir=tmp_root / "environments", profile="staging")
    assert "BUG_REPORTS_PATH" not in os.environ and "PATH_INGESTION_SOURCE" not in os.environ


def test_the_real_overlay_keeps_bug_reports_in_the_staging_state():
    s = load_settings("it", profile="staging")
    raw = Path(str(s.get("pull.bug_reports.dev_dir")))
    assert not raw.is_absolute() and raw.as_posix().startswith("deploy/staging/state/")
