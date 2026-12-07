"""Settings, secrets, state directory, run id, atomic writes and the lock of the sync tools (interfaces.md a, b, i).

Standard library only at module level. The two third-party readers (Dynaconf for the tracked `sync.*` settings,
python-dotenv for `environments/.env.<env>.sync`) are imported inside the functions that need them, so importing
this module for the constants, exceptions, run ids or the lock needs nothing outside the standard library.
Secrets are returned as a dict and never put into os.environ.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import ipaddress
import os
import secrets
import subprocess
import sys
import time
import warnings
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping
from urllib.parse import urlsplit

ENVIRONMENTS = ("metal", "general", "it")
PROFILES = ("staging",)  # `--profile staging`: the local staging stack (deploy/staging/) instead of the live dev databases and the VPS
REPO_ROOT = Path(__file__).resolve().parents[1]

# Exit codes of every sync tool (interfaces.md i).
EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_PRECONDITION = 2  # handshake or precondition failed, including a held lock
EXIT_GUARD = 3  # a guard tripped before any write
EXIT_VERIFY = 4  # verification found differences

LOCK_MESSAGE = "another sync command holds the lock"


class SyncError(Exception):
    """Base of the sync exceptions; `exit_code` is what the command line should exit with. Messages carry no row content or secrets."""

    exit_code = EXIT_FAILURE


class PreconditionError(SyncError):
    exit_code = EXIT_PRECONDITION


class ConfigError(PreconditionError):
    """A missing or unusable tracked setting or secret file."""


class LockHeldError(PreconditionError):
    pass


class GuardError(SyncError):
    exit_code = EXIT_GUARD


class VerificationError(SyncError):
    exit_code = EXIT_VERIFY


# --------------------------------------------------------------------------------------------- tracked settings

def _check_env(env: str) -> str:
    if env not in ENVIRONMENTS:
        raise ConfigError(f"unknown environment {env!r}; expected one of {', '.join(ENVIRONMENTS)}")
    return env


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k).lower(): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _check_profile(profile: str | None) -> str | None:
    if profile is not None and profile not in PROFILES:
        raise ConfigError(f"unknown profile {profile!r}; expected one of {', '.join(PROFILES)}")
    return profile


def profile_overlay_path(env: str, profile: str, root: Path | None = None) -> Path:
    """The tracked overlay of a profile, merged last: `deploy/<profile>/sync.<env>.yaml`."""
    base = Path(root) if root is not None else REPO_ROOT
    return base / "deploy" / profile / f"sync.{env}.yaml"


def load_sync_settings(env: str, root: Path | None = None, profile: str | None = None) -> dict:
    """The `sync` group of settings.yaml merged with settings.<env>.yaml (with a profile, deploy/<profile>/sync.<env>.yaml is
    merged last), as a plain dict with lower-case keys.

    Built from these files only: the process environment cannot override a value ("no env-var fallback"), and the
    global `config.settings` object is not touched, so this works whatever APP_ENV the shell has.
    """
    _check_env(env)
    _check_profile(profile)
    base = Path(root) if root is not None else REPO_ROOT
    files = [base / "environments" / "settings.yaml", base / "environments" / f"settings.{env}.yaml"]
    if profile is not None:
        files.append(profile_overlay_path(env, profile, base))
    return _read_sync_group(files)


def _read_sync_group(files: list[Path]) -> dict:
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise ConfigError(f"settings file not found: {', '.join(missing)}")
    from dynaconf import Dynaconf

    instance = Dynaconf(
        envvar_prefix="SYNC_SETTINGS_NEVER_SET_IN_ENV",  # a prefix nobody uses: no environment variable overrides a tracked value
        merge_enabled=True,
        load_dotenv=False,
        settings_files=[str(f) for f in files],
    )
    group = instance.get("sync")
    if group is None:
        raise ConfigError("no `sync:` block in the tracked settings")
    return _plain(group)


class SyncSettings:
    """Dotted-path access to the `sync.*` settings of one environment."""

    def __init__(self, env: str, data: dict, root: Path | None = None, profile: str | None = None):
        self.env = _check_env(env)
        self.data = data
        self.root = Path(root) if root is not None else REPO_ROOT
        self.profile = _check_profile(profile)

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def require(self, path: str) -> Any:
        """The value at `path`; a missing, empty or zero placeholder fails loudly (exit 2) and names the key and file."""
        value = self.get(path)
        if value is None or value == "" or value == 0 or value == []:
            raise ConfigError(
                f"tracked setting sync.{path} is not set for environment {self.env!r}; "
                f"fill it in environments/settings.{self.env}.yaml (it is an empty placeholder on purpose)"
            )
        return value

    @property
    def state_dir(self) -> Path:
        return state_dir(self)


def load_settings(env: str, root: Path | None = None, profile: str | None = None) -> SyncSettings:
    return SyncSettings(env, load_sync_settings(env, root, profile), root, profile)


# ---------------------------------------------------------------------------------------------------- profiles

def absolute_dir(text: str) -> str:
    """`--live-env-dir` made absolute once, at parse time: the printed apply and resume commands then stay right from any cwd. A path the
    printed commands could not carry (sync.report.command_tokens: letters, digits, space and `_,.:/\\-` only) is refused here, by
    argparse (exit 2), rather than by the report printer after the dry run."""
    from sync.report import _PATH_VALUE  # sync.report imports this module: a late import

    value = Path(os.path.abspath(text)).as_posix()
    if not _PATH_VALUE.match(value):
        raise argparse.ArgumentTypeError("must be a plain path (letters, digits, space and _ , . : / \\ - only)")
    return value


def add_profile_argument(parser: argparse.ArgumentParser) -> None:
    """`--profile staging` (default none: the live dev databases and the VPS). Every sync command line has it."""
    parser.add_argument("--profile", default=None, choices=PROFILES,
                        help="target the local staging stack (deploy/staging/) instead of the VPS; dev is then the staging dev database")
    parser.add_argument("--live-env-dir", default=None, metavar="DIR", type=absolute_dir,
                        help="with --profile: the directory holding the live .env.{metal,general,it} the staging guard compares "
                             "against (default <repo>/environments; from a worktree pass <main checkout>/environments)")


def profile_flags(args: argparse.Namespace) -> list[str]:
    """`["--profile", P]` (plus `["--live-env-dir", DIR]` when given) when the command ran with a profile, else `[]`: printed apply and
    resume commands and the argv of the `sync.run` children keep it, so a command copied from a staging report never targets the live
    environment and keeps comparing against the same live env files."""
    profile = getattr(args, "profile", None)
    if not profile:
        return []
    live_env_dir = getattr(args, "live_env_dir", None)
    return ["--profile", profile] + (["--live-env-dir", str(live_env_dir)] if live_env_dir else [])


# The keys the profile overlay itself must set: one it left out would silently fall back to the live value of settings.<env>.yaml.
PROFILE_KEYS = ("state_dir", "dev.database", "prod.database", "prod.writer_role", "prod.reader_role", "prod.ssh_alias",
                "prod.gate_alias", "prod.upload_alias", "prod.local_port", "prod.pg_host", "prod.pg_port", "prod.api_url",
                "pull.bug_reports.dev_dir", "pull.contribution_inbox.dev_dir")
_ALIAS_KEYS = ("prod.ssh_alias", "prod.gate_alias", "prod.upload_alias")
LIVE_TUNNEL_PORTS = (16432, 16434, 16436)  # sync.prod.local_port of metal, general and it (environments/settings.<env>.yaml)


def ssh_effective_config(alias: str, ssh_bin: str | None = None) -> str:
    """The whole output of `ssh -G <alias>`: the configuration ssh would use (reads the ssh config, connects to nothing)."""
    try:
        result = subprocess.run([ssh_bin or "ssh", "-G", alias], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ConfigError(f"cannot resolve ssh alias {alias!r} ({type(exc).__name__})") from None
    if result.returncode != 0:
        raise ConfigError(f"cannot resolve ssh alias {alias!r} (ssh -G exit {result.returncode})")
    return result.stdout


def _ssh_values(output: str, key: str) -> list[str]:
    values = []
    for line in output.splitlines():
        name, _, value = line.strip().partition(" ")
        if name.lower() == key:
            values.append(value.strip())
    return values


def resolve_ssh_hostname(alias: str, ssh_bin: str | None = None) -> str:
    """The host an ssh alias really connects to: the `hostname` line of `ssh -G <alias>`."""
    hosts = _ssh_values(ssh_effective_config(alias, ssh_bin), "hostname")
    if not hosts:
        raise ConfigError(f"ssh -G {alias} printed no hostname")
    return hosts[0]


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    host = host.strip().strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _database_names(path: Path) -> set[str]:
    """The database names of DATABASE_URL and DATABASE_URL_READONLY in one env file (never the URLs themselves)."""
    if not path.exists():
        return set()
    from dotenv import dotenv_values

    values = dotenv_values(path)
    names = set()
    for key in ("DATABASE_URL", "DATABASE_URL_READONLY"):
        url = values.get(key)
        if url:
            name = urlsplit(url).path.lstrip("/")
            if name:
                names.add(name)
    return names


def _base_path(path: Path, key: str = "BASE_PATH") -> str | None:
    """BASE_PATH (or `key`, e.g. PATH_INGESTION_SOURCE) of one env file (the library folder or its inbox; used only to keep staging writes
    out of it, never printed)."""
    if not path.exists():
        return None
    from dotenv import dotenv_values

    return dotenv_values(path).get(key) or None


def _under(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
    except ValueError:
        return False
    return True


def check_profile_targets(settings: SyncSettings, ssh_resolver: Callable[[str], str] = ssh_effective_config,
                          live_env_dir: Path | str | None = None) -> None:
    """Guards of a profiled run, before anything is opened (ConfigError, exit 2): the overlay sets every target key itself; the three
    ssh aliases are aliases of the profile that resolve to the loopback with no ProxyJump/ProxyCommand (`ssh_resolver` returns the
    whole `ssh -G` output); prod.api_url is a loopback URL; the state directory is not
    the live one; the dev database is none of the live dev databases (environments/.env.<env> of every environment) and is the one
    the profile's dev file (environments/.env.<env>.<profile>) names. `live_env_dir` (--live-env-dir) is where the live
    .env.<env> files are read from instead of <root>/environments (a worktree has none of its own); it must exist."""
    profile = settings.profile
    if profile is None:
        raise ConfigError("no profile selected; check_profile_targets guards a profiled run only")
    env = settings.env
    overlay = profile_overlay_path(env, profile, settings.root)
    shown = f"deploy/{profile}/{overlay.name}"
    own = SyncSettings(env, _read_sync_group([overlay]), settings.root, profile)
    for key in PROFILE_KEYS:
        value = own.get(key)
        if value is None or value == "" or value == 0:
            raise ConfigError(f"profile {profile}: sync.{key} is not set in {shown}")

    if ssh_resolver is ssh_effective_config:  # the real resolver asks the configured ssh binary
        ssh_bin = settings.get("ssh_bin")
        ssh_resolver = lambda alias: ssh_effective_config(alias, ssh_bin)  # noqa: E731
    prefix = f"memes-{profile}-"
    for key in _ALIAS_KEYS:
        alias = str(settings.get(key))
        if not alias.startswith(prefix):
            raise ConfigError(f"profile {profile}: sync.{key} {alias!r} is not a {profile} alias (expected {prefix}*)")
        output = ssh_resolver(alias)
        hosts = _ssh_values(output, "hostname")
        host = hosts[0] if hosts else None
        if not _is_loopback(host):
            raise ConfigError(f"profile {profile}: ssh alias {alias!r} resolves to {host!r}, not to the loopback")
        # A loopback hostname reached through a jump host or a proxy command is the loopback of another machine.
        for key in ("proxyjump", "proxycommand"):
            if any(value.lower() != "none" for value in _ssh_values(output, key)):
                raise ConfigError(f"profile {profile}: ssh alias {alias!r} goes through a {key} (ssh -G); the staging aliases connect directly")
    if not _is_loopback(urlsplit(str(settings.get("prod.api_url"))).hostname):
        raise ConfigError(f"profile {profile}: sync.prod.api_url is not a loopback URL")
    local_port = int(settings.get("prod.local_port"))
    if local_port in LIVE_TUNNEL_PORTS:
        raise ConfigError(f"profile {profile}: sync.prod.local_port {local_port} is a live tunnel port "
                          f"({', '.join(map(str, LIVE_TUNNEL_PORTS))})")

    if state_dir(settings).resolve() == state_dir(load_settings(env, settings.root)).resolve():
        raise ConfigError(f"profile {profile}: sync.state_dir is the live state directory")

    dev_db = str(settings.get("dev.database"))
    env_dir = settings.root / "environments"
    if live_env_dir is None:
        live_dir, shown_dir = env_dir, "environments"
    else:
        live_dir = Path(live_env_dir)
        shown_dir = live_dir.as_posix()
        if not live_dir.is_dir():
            raise ConfigError(f"profile {profile}: --live-env-dir {shown_dir} is not a directory")
        if not (live_dir / f".env.{env}").is_file():
            # An explicit directory is a promise that the guard can run: a wrong one (the checkout root instead of its environments/)
            # is refused, never downgraded to the warning below.
            raise ConfigError(f"profile {profile}: --live-env-dir {shown_dir} holds no .env.{env}")
    live_files = [live_dir / f".env.{other}" for other in ENVIRONMENTS]
    if live_env_dir is None and not any(f.exists() for f in live_files):
        # A machine without any live env file (CI, a fresh clone) has no live dev database to compare with: the guard cannot run.
        # Said out loud rather than skipped silently; only the file names are named, never a value.
        warnings.warn(f"profile {profile}: live-database guard could not run: none of "
                      f"{', '.join(shown_dir + '/' + f.name for f in live_files)} exists", stacklevel=2)
    for path in live_files:
        if dev_db in _database_names(path):
            raise ConfigError(f"profile {profile}: sync.dev.database {dev_db!r} is a live dev database ({shown_dir}/{path.name})")
    # Files the profile writes on this machine (pulled bug reports) stay out of every library folder: the staging dev file's BASE_PATH is
    # the live one (the clone serves the live images read-only), and so are the live env files' ones.
    bug_dir = Path(str(settings.get("pull.bug_reports.dev_dir")))
    if not bug_dir.is_absolute():
        bug_dir = settings.root / bug_dir
    for path in [env_dir / f".env.{env}.{profile}", *live_files]:
        base = _base_path(path)
        if base and _under(bug_dir, Path(base)):
            raise ConfigError(f"profile {profile}: sync.pull.bug_reports.dev_dir is under the BASE_PATH of {path.name}")
    # Pulled contribution uploads (auth A6) likewise: never the live library, never a live ingestion inbox (PATH_INGESTION_SOURCE), in
    # either direction (a directory containing one of them is refused too).
    inbox_dir = Path(str(settings.get("pull.contribution_inbox.dev_dir")))
    if not inbox_dir.is_absolute():
        inbox_dir = settings.root / inbox_dir
    for path in [env_dir / f".env.{env}.{profile}", *live_files]:
        for key in ("BASE_PATH", "PATH_INGESTION_SOURCE"):
            value = _base_path(path, key)
            if value and (_under(inbox_dir, Path(value)) or _under(Path(value), inbox_dir)):
                raise ConfigError(f"profile {profile}: sync.pull.contribution_inbox.dev_dir overlaps the {key} of {path.name}")
    named = _database_names(env_dir / f".env.{env}.{profile}")
    if named != {dev_db}:  # also refuses a staging dev file that names no database (or does not exist)
        raise ConfigError(f"profile {profile}: DATABASE_URL/DATABASE_URL_READONLY of environments/.env.{env}.{profile} "
                          f"must name sync.dev.database {dev_db!r} and nothing else")


def load_cli_settings(env: str, profile: str | None = None, live_env_dir: Path | str | None = None) -> SyncSettings:
    """What a command line loads: the settings and, with a profile, the target guards (before anything is opened). `--live-env-dir`
    only means something to the profile guard, so it is refused without a profile."""
    if live_env_dir is not None and profile is None:
        raise ConfigError("--live-env-dir is only meaningful with --profile")
    settings = load_settings(env, profile=profile)
    if profile is not None:
        check_profile_targets(settings, live_env_dir=live_env_dir)
    return settings


# ------------------------------------------------------------------------------------------------- secrets file

def _git_tracks(path: Path, cwd: Path) -> bool:
    try:
        result = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", str(path)],
            cwd=str(cwd), capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False  # no git available: the .gitignore rule is the remaining guard
    return result.returncode == 0


def other_accounts_can_read(path: Path) -> list[str]:
    """Names of accounts other than the current user, SYSTEM and Administrators that can read `path` (Windows ACL), or
    ['group/other'] for POSIX mode bits. Empty when nothing was found or the check is unavailable."""
    if os.name != "nt":
        mode = path.stat().st_mode
        return ["group/other"] if mode & 0o077 else []
    try:
        out = subprocess.run(["icacls", str(path)], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    me = (os.environ.get("USERNAME") or "").lower()
    allowed = ("nt authority\\system", "builtin\\administrators", "nt authority\\system", "creator owner")
    found = []
    for line in out.splitlines():
        line = line.strip()
        if path.name in line:
            line = line.split(path.name, 1)[1].strip()
        if "(" not in line or ":" not in line:
            continue
        principal, rights = line.rsplit(":", 1)[0], line.rsplit(":", 1)[1]
        # "principal:(R)" or "principal:(I)(F)"; deny entries start with (DENY)
        principal = principal.strip()
        low = principal.lower()
        if "(deny)" in rights.lower():
            continue
        if low in allowed or (me and low.endswith("\\" + me)):
            continue
        if any(token in rights for token in ("(F)", "(M)", "(RX)", "(R)", "(GR)", "(GA)")):
            found.append(principal)
    return sorted(set(found))


def ambient_prod_variables() -> list[str]:
    return sorted(k for k in os.environ if k.upper().startswith("PROD_"))


def secrets_file_name(env: str, profile: str | None = None) -> str:
    return f".env.{env}.{profile}.sync" if profile else f".env.{env}.sync"


def load_secrets(env: str, root: Path | None = None, profile: str | None = None) -> dict[str, str]:
    """`environments/.env.<env>.sync` (with a profile `environments/.env.<env>.<profile>.sync`) as a dict (never os.environ).
    Refuses a git-tracked file, warns about readability by other Windows accounts, and warns (naming the variables, never their
    values) about ambient PROD_* variables, which are ignored."""
    _check_env(env)
    _check_profile(profile)
    base = Path(root) if root is not None else REPO_ROOT
    name = secrets_file_name(env, profile)
    path = base / "environments" / name
    ambient = ambient_prod_variables()
    if ambient:
        warnings.warn(f"ignoring ambient environment variables {', '.join(ambient)}: sync reads only {path.name}", stacklevel=2)
    if not path.exists():
        raise ConfigError(f"secrets file not found: environments/{name}")
    if _git_tracks(path, base):
        raise ConfigError(f"environments/{name} is tracked by git; refusing to read it")
    readers = other_accounts_can_read(path)
    if readers:
        warnings.warn(f"environments/{name} is readable by other accounts: {', '.join(readers)}", stacklevel=2)
    from dotenv import dotenv_values

    return {k: v for k, v in dotenv_values(path).items() if v is not None}


# ------------------------------------------------------------------------------------------------ state, run id

def state_dir(settings: SyncSettings, create: bool = False) -> Path:
    raw = settings.get("state_dir") or "Storage/sync-state/{env}"
    path = Path(str(raw).replace("{env}", settings.env))
    if not path.is_absolute():
        path = settings.root / path
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def new_run_id(now: _dt.datetime | None = None) -> str:
    """`YYYYMMDDTHHMMSSZ-<8 hex>`."""
    now = now or _dt.datetime.now(_dt.timezone.utc)
    if now.tzinfo is not None:
        now = now.astimezone(_dt.timezone.utc)
    return f"{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"


def run_dir(settings: SyncSettings, run_id: str, create: bool = True) -> Path:
    path = state_dir(settings) / "runs" / run_id
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


DRY_MARKER = "dry"


def mark_dry(folder: Path) -> Path:
    """Put the empty `dry` marker in a run folder: no consumer accepts a file from it."""
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / DRY_MARKER
    atomic_write(marker, b"")
    return marker


def is_dry(folder: Path) -> bool:
    return (Path(folder) / DRY_MARKER).exists()


def replace_with_retry(tmp: Path | str, path: Path | str) -> None:
    """`os.replace` that retries on Windows: a virus scanner or indexer can hold the target for a moment (PermissionError, WinError 32).
    The one copy of that loop: `atomic_write` and `report.atomic_write_text` both call it."""
    for attempt in range(8):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 7:
                raise
            time.sleep(0.05 * (attempt + 1))


def atomic_write(path: Path, data: bytes | str) -> None:
    """Write temp file in the same directory, fsync, os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data.encode("utf-8") if isinstance(data, str) else data
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        replace_with_retry(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


# --------------------------------------------------------------------------------------------------------- lock

def _try_lock(fd: int) -> bool:
    if os.name == "nt":
        import msvcrt

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        with contextlib.suppress(OSError):
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)


@contextlib.contextmanager
def exclusive_lock(settings_or_dir: SyncSettings | Path) -> Iterator[Path]:
    """Hold the OS exclusive lock `<state dir>/lock` for the whole command. A second holder gets LockHeldError (exit 2)."""
    directory = state_dir(settings_or_dir, create=True) if isinstance(settings_or_dir, SyncSettings) else Path(settings_or_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if not _try_lock(fd):
            raise LockHeldError(LOCK_MESSAGE)
        try:
            yield path
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


def exit_code_for(exc: BaseException) -> int:
    return exc.exit_code if isinstance(exc, SyncError) else EXIT_FAILURE


def die(exc: SyncError) -> "None":
    """Print the one-line reason to stderr and exit with the code of the exception."""
    print(f"sync: {exc}", file=sys.stderr)
    raise SystemExit(exc.exit_code)
