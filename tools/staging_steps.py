"""Pure parts of the local staging stack tool (A0, `python -m tools.staging`): the env file (keys, defaults, parsing, rendering) and
the argument lists of every step. Nothing here runs a process, opens a socket or writes a file; tools/staging.py does that.

A step is (name, argv, env): `env` holds only what the step adds to the environment (passwords travel there, never in argv). The
stack is environment `it` with the prod files deploy/prod/compose.yaml and deploy/prod/edge/compose.yaml plus the overlays under
deploy/staging (see deploy/staging/README.md). New services add their steps here (`up_steps` keeps the order)."""
from __future__ import annotations

import ipaddress
import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qsl, quote, unquote, urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "deploy" / "staging" / "env" / "staging.env.example"

STACK_PROJECT = "memes-staging-it"
EDGE_PROJECT = "memes-staging-edge"
EDGE_NETWORK = "memes-staging-edge"
EDGE_SUBNET = "172.30.10.0/24"
PROJECT_SUBNET = "172.31.13.0/24"
DB_CONTAINER = f"{STACK_PROJECT}-db-1"  # compose's name for the first container of service db
DEVCLONE_CONTAINER = f"{STACK_PROJECT}-devclone-1"
DEVCLONE_PROFILE = "devclone"  # compose profile of the dev clone database: `up` never starts it, `clone-dev` does
BACKEND_IMAGE = "memes-backend:staging"
MIGRATE_IMAGE = "memes-migrate:staging"
CONFIRM_RESET = "reset staging"

# Ports init chooses (key -> default) and ports it never accepts: the always-on dev backends, frontends and databases, the sync
# tunnels, the observability tunnel (19090) and Grafana (3300).
PORT_DEFAULTS = {
    "STAGING_HTTPS_PORT": 18443,
    "STAGING_SSH_PORT": 12222,
    "STAGING_DEVCLONE_PORT": 15446,
    "PG_PORT": 16446,
    "STAGING_TUNNEL_PORT": 17436,
}
RESERVED_PORTS = frozenset({8081, 8082, 8083, 5173, 5174, 5175, 5432, 5434, 5436, 16432, 16434, 16436, 19090, 3300})

PASSWORD_KEYS = ("MEMES_PW_OWNER", "MEMES_PW_APP", "MEMES_PW_SYNC_W", "MEMES_PW_SYNC_R", "MEMES_PW_RO")
DEVCLONE_PASSWORD_KEYS = ("DEVCLONE_PASSWORD", "DEVCLONE_RO_PASSWORD")
PASSWORD_RE = re.compile(r"[A-Za-z0-9+/=_.~-]{24,}")
SECRET_KEYS = frozenset(PASSWORD_KEYS + DEVCLONE_PASSWORD_KEYS + ("POSTGRES_PASSWORD", "DATABASE_URL", "DATABASE_URL_OWNER",
                                                                  "AUTH_STATE_SECRET", "GOOGLE_OAUTH_CLIENT_SECRET"))
# Sign-in (auth A1, ruling R1): placeholders for the Google web client (non-empty, so the prod startup check passes; sign-in fails until
# the owner fills real values) and the cors block of the backend (R10), derived on every init from the HTTPS port and the LAN address.
GOOGLE_PLACEHOLDER = "not-configured"
GOOGLE_KEYS = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET")
CORS_KEY = "STAGING_BACKEND_CORS"

# Directories under deploy/staging/state/ (git-ignored). files/images/ is filled by the sync files promote, not by this tool; files/ is ONE
# mount of the ssh host holding images/, work/ and retired/, because the gate renames from work/ into images/ and a rename across two bind
# mounts fails (EXDEV). host-keys/ keeps the host's sshd keys across container recreation. The Postgres data is the named volume
# staging_pgdata (compose.staging.yaml), not a directory here.
STATE_SUBDIRS = ("pgconf", "files/images", "files/work", "files/retired", "bug-reports", "contributions-inbox", "logs/backend",
                 "logs/postgres", "logs/caddy", "web", "web-unused", "keys", "host-keys")

# The ssh host (service `host`): one ed25519 keypair per role in state/keys/<name> (private, never printed or committed) and <name>.pub
# (mounted read-only into the host, given to deploy/prod/host/setup-host.sh). The ssh alias of each role (deploy/staging/sync.it.yaml) and
# the account setup-host.sh puts the key on.
KEY_NAMES = ("tunnel", "verb", "upload")
SSH_ALIASES = {"tunnel": ("memes-staging-it", "memesync-it"), "verb": ("memes-staging-it-sync", "memesync-it"),
               "upload": ("memes-staging-it-up", "memeup-it")}


class StagingError(Exception):
    """A refusal with a one-line message for the operator."""


class Step(NamedTuple):
    name: str
    argv: list[str]
    env: dict[str, str]


def env_file(root: Path) -> Path:
    return root / "deploy" / "staging" / "env" / "staging.env"


def state_dir(root: Path) -> Path:
    return root / "deploy" / "staging" / "state"


@dataclass(frozen=True)
class StagingConfig:
    values: dict[str, str]
    root: Path = ROOT
    env_path: Path = field(default=None)  # type: ignore[assignment]
    bash: str = "bash"

    @property
    def state(self) -> Path:
        return state_dir(self.root)

    @property
    def lan_ip(self) -> str | None:
        return self.values.get("STAGING_LAN_BIND") or None

    @property
    def https_port(self) -> str:
        return self.values["STAGING_HTTPS_PORT"]


# ------------------------------------------------------------------------------------------------------------------ env file

def parse_env(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip()
    return out


def example_keys() -> list[str]:
    return list(parse_env(EXAMPLE.read_text(encoding="utf-8")))


def load_config(path: Path, root: Path = ROOT, check: bool = True, bash: str = "bash") -> StagingConfig:
    if not path.is_file():
        raise StagingError(f"no {path.name}: run `python -m tools.staging init` first")
    values = parse_env(path.read_text(encoding="utf-8"))
    if check:
        missing = [key for key in example_keys() if key not in values]
        if missing:
            raise StagingError(f"{path.name} lacks {', '.join(missing)}: run `python -m tools.staging init` again")
    return StagingConfig(values=values, root=root, env_path=path, bash=bash)


def new_password() -> str:
    value = secrets.token_urlsafe(32)  # 43 characters of [A-Za-z0-9_-]
    assert PASSWORD_RE.fullmatch(value)
    return value


def validate_lan_ip(text: str) -> str:
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        raise StagingError(f"--lan-ip {text!r} is not an IP address") from None
    if ip.version != 4 or ip.is_unspecified or ip.is_loopback or ip.is_multicast:
        raise StagingError(f"--lan-ip {text!r} must be the IPv4 address of this workstation on the LAN")
    return str(ip)


def backend_cors(https_port: str, lan_ip: str | None) -> str:
    """The backend's `cors` block as one env value (TOML inline table, read by Dynaconf from the env var CORS). The whole block, with
    dynaconf_merge=false, replaces the YAML one: CORS__ORIGINS would be appended to the it overlay's list (merge_enabled), leaving its
    prod hostname first, and the first origin is the one the sign-in redirect URI is built from."""
    origins = [f"https://localhost:{https_port}"] + ([f"https://{lan_ip}:{https_port}"] if lan_ip else [])
    listed = ",".join(f'"{origin}"' for origin in origins)
    return f"{{origins=[{listed}],allow_credentials=false,dynaconf_merge=false}}"


def init_values(root: Path, existing: dict[str, str], lan_ip: str | None) -> tuple[dict[str, str], set[str]]:
    """The full value set: every existing value is kept; missing keys get their default (fixed values of the example, ports,
    fresh passwords, absolute state paths). Returns the values and the keys that were added. `lan_ip` (validated) replaces the LAN
    keys; without it they stay as they were."""
    state = state_dir(root).as_posix()
    defaults = parse_env(EXAMPLE.read_text(encoding="utf-8"))
    defaults.update({key: str(port) for key, port in PORT_DEFAULTS.items()})
    defaults.update({key: new_password() for key in PASSWORD_KEYS + DEVCLONE_PASSWORD_KEYS + ("POSTGRES_PASSWORD", "AUTH_STATE_SECRET")})
    defaults.update({key: GOOGLE_PLACEHOLDER for key in GOOGLE_KEYS})
    defaults.update({
        "STAGING_STATE_DIR": state,
        "IMAGES_DIR": f"{state}/files/images",
        "BUG_REPORTS_DIR": f"{state}/bug-reports",
        "CONTRIBUTIONS_INBOX_DIR": f"{state}/contributions-inbox",
        "PGCONF_DIR": f"{state}/pgconf",
        "LOGS_DIR": f"{state}/logs",
        "WEB_ROOT_IT": f"{state}/web",
        "WEB_ROOT_METAL": f"{state}/web-unused",
        "WEB_ROOT_GENERAL": f"{state}/web-unused",
    })
    values = {key: existing[key] if existing.get(key) else defaults[key] for key in defaults}
    for key, value in existing.items():  # keys a later task adds by hand or a newer example dropped: kept as they are
        values.setdefault(key, value)
    # the URLs follow the (kept) passwords
    if not existing.get("DATABASE_URL"):
        values["DATABASE_URL"] = f"postgresql+asyncpg://memes_it_app:{values['MEMES_PW_APP']}@db:5432/memes_it"
    if not existing.get("DATABASE_URL_OWNER"):
        values["DATABASE_URL_OWNER"] = (f"postgresql+asyncpg://memes_it_owner:{values['MEMES_PW_OWNER']}"
                                        "@/memes_it?host=/var/run/postgresql")
    if lan_ip:
        values["STAGING_LAN_BIND"] = lan_ip
        values["STAGING_LAN_HOST"] = lan_ip
    values[CORS_KEY] = backend_cors(values["STAGING_HTTPS_PORT"], values.get("STAGING_LAN_BIND") or None)
    added = {key for key in values if not existing.get(key)}
    return values, added


def port_problems(values: dict[str, str]) -> list[str]:
    """Static checks of the configured ports: numeric, distinct, not reserved."""
    problems = []
    seen: dict[int, str] = {}
    for key in PORT_DEFAULTS:
        text = values.get(key, "")
        if not text.isdigit() or not 1024 <= int(text) <= 65535:
            problems.append(f"{key}={text!r} is not a port between 1024 and 65535")
            continue
        port = int(text)
        if port in RESERVED_PORTS:
            problems.append(f"port {port} ({key}) is reserved for the always-on dev environments or tunnels")
        if port in seen:
            problems.append(f"port {port} is set for both {seen[port]} and {key}")
        seen[port] = key
    return problems


def render_env(values: dict[str, str]) -> str:
    """The example's lines (comments and order kept) with the values filled in; keys the example does not know go last."""
    lines = []
    known = set()
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key = line.partition("=")[0].strip()
            known.add(key)
            lines.append(f"{key}={values.get(key, '')}")
        else:
            lines.append(line)
    extra = [key for key in values if key not in known]
    if extra:
        lines.append("# kept from an earlier file")
        lines.extend(f"{key}={values[key]}" for key in extra)
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------------------------- steps

def _p(path: Path) -> str:
    return path.as_posix()


def compose_stack(cfg: StagingConfig) -> list[str]:
    deploy = cfg.root / "deploy"
    return ["docker", "compose", "-p", STACK_PROJECT, "-f", _p(deploy / "prod" / "compose.yaml"),
            "-f", _p(deploy / "staging" / "compose.staging.yaml"), "--env-file", _p(cfg.env_path)]


def compose_edge(cfg: StagingConfig) -> list[str]:
    deploy = cfg.root / "deploy"
    argv = ["docker", "compose", "-p", EDGE_PROJECT, "-f", _p(deploy / "prod" / "edge" / "compose.yaml"),
            "-f", _p(deploy / "staging" / "edge" / "compose.staging.yaml")]
    if cfg.lan_ip:
        argv += ["-f", _p(deploy / "staging" / "edge" / "compose.lan.yaml")]
    return argv + ["--env-file", _p(cfg.env_path)]


def _provision(cfg: StagingConfig, *args: str) -> list[str]:
    return [cfg.bash, _p(cfg.root / "deploy" / "prod" / "postgres" / "provision.sh"), *args]


def _provision_env(cfg: StagingConfig) -> dict[str, str]:
    return {"MEMES_DB_CONTAINER": DB_CONTAINER, "MEMES_PROJECT_SUBNET": PROJECT_SUBNET, "MSYS_NO_PATHCONV": "1"}


# Exit code of the provision probe for "first provisioning": no database memes_it, or one without alembic_version (no migration has
# run yet). 0 means a migrated database. Any other code (docker exec 125-127, psql 1-3, a db container that is down) is a failed
# step: `up` never guesses a path.
PROBE_FIRST_PROVISIONING = 10
_PROBE_DB = "memes_it"
_PROBE_SCRIPT = (
    f"exists=$(psql -X -q -At -d postgres -c \"SELECT 1 FROM pg_database WHERE datname = '{_PROBE_DB}'\") || exit 1; "
    f"[ \"$exists\" = 1 ] || exit {PROBE_FIRST_PROVISIONING}; "
    f"schema=$(psql -X -q -At -d {_PROBE_DB} -c \"SELECT to_regclass('public.alembic_version') IS NOT NULL\") || exit 1; "
    f"[ \"$schema\" = t ] && exit 0; exit {PROBE_FIRST_PROVISIONING}"
)


def provision_probe_step() -> Step:
    """Asks the running db container, as the bootstrap superuser over its socket (provision.sh's own path), whether `memes_it` has a
    schema. It reads the real state, not a marker file: a marker could survive a `docker volume rm` or miss a half-done first run.
    The condition is the one roles.<env>.sql uses to skip its table grants, so the first-provisioning path can never meet the
    "relation does not exist" failure either."""
    return Step("provision-probe", ["docker", "exec", "-u", "postgres", DB_CONTAINER, "sh", "-c", _PROBE_SCRIPT], {})


def up_head_steps(cfg: StagingConfig) -> list[Step]:
    """The steps of `up` before the provision probe: images, the rendered Postgres config, a running db."""
    root = cfg.root
    return [
        Step("build-backend", ["docker", "build", "-f", _p(root / "Dockerfile.backend"), "-t", BACKEND_IMAGE, _p(root)], {}),
        Step("build-migrate", ["docker", "build", "-f", _p(root / "Dockerfile.migrate"), "-t", MIGRATE_IMAGE, _p(root)], {}),
        Step("render-pgconf", _provision(cfg, "render", "it", cfg.values["PGCONF_DIR"]), _provision_env(cfg)),
        Step("db-up", compose_stack(cfg) + ["up", "-d", "--wait", "db"], {}),
    ]


def build_web_step(root: Path, out_dir: Path, env_name: str) -> Step:
    """The prod SPA build: VITE_STAGE=prod hides the dev-only features; the API is same-origin behind Caddy (empty base URL).
    Shared by `up` (staging) and tools.prod_web (the VPS archive), so both ship the same build."""
    return Step("build-web", ["pnpm", "--dir", _p(root / "Frontend" / "memes-frontend"), "run", "build",
                              "--outDir", _p(out_dir), "--emptyOutDir"],
                {"VITE_STAGE": "prod", "VITE_BACKEND_API_URL": "", "VITE_ENV_NAME": env_name})


def up_tail_steps(cfg: StagingConfig, *, first_provisioning: bool) -> list[Step]:
    """The steps of `up` after the probe, following the VPS (deploy/prod/README.md). First provisioning: `provision.sh apply`
    (database, extensions, roles, monitor role, passwords, markers), the `migrate` service, `provision.sh grants`. An existing database
    takes the release path: the `migrate` service (`sync.release all`: migrate, grants as the owner, verify-grants), then
    `provision.sh grants` (the roles file as the superuser and the monitor role, as the VPS does after a release that needs it).
    `apply` is not run there: its roles file would grant on the tables of a migration that has not run yet."""
    root = cfg.root
    stack, edge = compose_stack(cfg), compose_edge(cfg)
    passwords = {key: cfg.values[key] for key in PASSWORD_KEYS}
    apply = ([Step("provision-apply", _provision(cfg, "apply", "it"), {**_provision_env(cfg), **passwords})]
             if first_provisioning else [])
    # A clone made before (`clone-dev` wrote its env file) comes back as it was after a `down`: its volume kept the database.
    devclone = ([Step("devclone-up", stack + ["--profile", DEVCLONE_PROFILE, "up", "-d", "--wait", "devclone"], {})]
                if clone_env_file(root).exists() else [])
    return [
        *apply,
        Step("migrate", stack + ["--profile", "ops", "run", "--rm", "migrate"], {}),
        Step("provision-grants", _provision(cfg, "grants", "it"), _provision_env(cfg)),
        # The prod SPA of `it`: VITE_STAGE=prod hides the dev-only features; the API is same-origin behind Caddy (empty base URL).
        build_web_step(root, cfg.state / "web", "it"),
        Step("stack-up", stack + ["up", "-d", "--wait", "db", "backend", "metrics"], {}),
        Step("edge-up", edge + ["up", "-d", "--wait"], {}),
        # The VPS-like ssh host (deploy/staging/host); --build so a changed entrypoint is picked up.
        Step("host-up", stack + ["up", "-d", "--build", "--wait", "host"], {}),
        *devclone,
    ]


def up_steps(cfg: StagingConfig, *, first_provisioning: bool) -> list[Step]:
    """The whole plan of `up` for one answer of the probe (the probe itself, between db-up and the rest, is run by tools/staging.py)."""
    return up_head_steps(cfg) + up_tail_steps(cfg, first_provisioning=first_provisioning)


def keygen_steps(root: Path) -> list[Step]:
    """ssh-keygen for every role whose private key is missing in state/keys/ (an existing key is never replaced)."""
    keys = state_dir(root) / "keys"
    return [Step(f"keygen-{name}", ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"{SSH_ALIASES[name][0]}-{name}",
                                    "-f", _p(keys / name)], {})
            for name in KEY_NAMES if not (keys / name).exists()]


def is_windows() -> bool:
    """The one place os.name is read for the key ACLs (tests monkeypatch this function)."""
    return os.name == "nt"


def private_file_acl_steps(files: list[tuple[str, Path]], user: str) -> list[Step]:
    """Windows only (chmod 600 is a no-op there): each (step name, path) loses its inherited ACL entries and keeps one, full control
    for `user`. Empty elsewhere."""
    if not is_windows():
        return []
    return [Step(name, ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"], {}) for name, path in files]


def key_acl_steps(root: Path, user: str) -> list[Step]:
    """OpenSSH refuses a private key whose inherited ACL lets other accounts read it ("Bad permissions"), so every private key (new or
    kept, so an older state is fixed too) is restricted to `user` (Windows only)."""
    keys = state_dir(root) / "keys"
    return private_file_acl_steps([(f"key-acl-{name}", keys / name) for name in KEY_NAMES], user)


def env_acl_steps(root: Path, user: str) -> list[Step]:
    """deploy/staging/env/staging.env (every staging password) restricted to `user` after init writes it (Windows only)."""
    return private_file_acl_steps([("env-acl", env_file(root))], user)


def clone_acl_steps(root: Path, user: str) -> list[Step]:
    """environments/.env.it.staging and .env.it.staging.sync restricted to `user` after clone-dev writes them (Windows only): the sync
    tools warn about a secrets file other accounts can read."""
    return private_file_acl_steps([("clone-env-acl", clone_env_file(root)), ("clone-sync-acl", clone_sync_file(root))], user)


# Caddy's local root CA (`tls internal`): created lazily on its first TLS start, in the caddy_data volume of the edge project. `up` (and
# `export-ca`) copy it to state/caddy-root.crt: the file to trust in a browser or on a phone, and sync.prod.ca_file of the staging profile.
CADDY_ROOT_IN_CONTAINER = "/data/caddy/pki/authorities/local/root.crt"
EXPORT_CA_TIMEOUT_S = 30.0
EXPORT_CA_INTERVAL_S = 2.0


def ca_file(root: Path) -> Path:
    return state_dir(root) / "caddy-root.crt"


def export_ca_step(cfg: StagingConfig) -> Step:
    return Step("export-ca", compose_edge(cfg) + ["cp", f"caddy:{CADDY_ROOT_IN_CONTAINER}", _p(ca_file(cfg.root))], {})


def ssh_config_block(cfg: StagingConfig) -> str:
    """The ~/.ssh/config entries of the three staging aliases (the sync tools refuse aliases that do not resolve to the loopback)."""
    keys = cfg.state / "keys"
    out = []
    for name in KEY_NAMES:
        alias, user = SSH_ALIASES[name]
        identity = _p(keys / name)
        if " " in identity:
            identity = f'"{identity}"'
        out += [f"Host {alias}", "    HostName 127.0.0.1", f"    Port {cfg.values['STAGING_SSH_PORT']}", f"    User {user}",
                f"    IdentityFile {identity}", "    IdentitiesOnly yes", ""]
    return "\n".join(out)


def down_steps(cfg: StagingConfig, volumes: bool = False) -> list[Step]:
    """Edge first (it uses the network the stack project owns), then the stack. `volumes` adds -v (reset only). The stack's down
    names both profiles (ops, devclone), so the dev clone goes too and reset's -v removes its volume."""
    tail = ["down", "-v"] if volumes else ["down"]
    return [
        Step("edge-down", compose_edge(cfg) + tail, {}),
        Step("stack-down", compose_stack(cfg) + ["--profile", "ops", "--profile", DEVCLONE_PROFILE] + tail, {}),
    ]


def status_steps(cfg: StagingConfig) -> list[Step]:
    return [
        Step("stack-status", compose_stack(cfg) + ["--profile", DEVCLONE_PROFILE, "ps", "-a"], {}),
        Step("edge-status", compose_edge(cfg) + ["ps", "-a"], {}),
    ]


def summary(cfg: StagingConfig) -> list[str]:
    """What status and init print: addresses and ports, never a secret."""
    v = cfg.values
    lines = [
        f"web and API: https://localhost:{v['STAGING_HTTPS_PORT']}",
        f"projects: {STACK_PROJECT} (db, backend, metrics, host), {EDGE_PROJECT} (caddy); network {EDGE_NETWORK} {EDGE_SUBNET}",
        f"staging db on 127.0.0.1:{v['PG_PORT']}; ssh host on 127.0.0.1:{v['STAGING_SSH_PORT']}; dev clone (clone-dev) on "
        f"127.0.0.1:{v['STAGING_DEVCLONE_PORT']}; reserved: sync tunnel {v['STAGING_TUNNEL_PORT']}",
    ]
    if cfg.lan_ip:
        lines.insert(1, f"LAN: https://{cfg.lan_ip}:{v['STAGING_HTTPS_PORT']}")
    return lines


# ---------------------------------------------------------------------------------------------------------------- dev clone
# `clone-dev`: the live dev database of `it` (environments/.env.it, read through DATABASE_URL_READONLY only) copied into the devclone
# service's database, plus the two env files the sync tools' --profile staging reads. pg_dump and pg_restore run inside the devclone
# container (the image's own client tools, version 18), so the workstation needs no Postgres client.

DEVCLONE_SUPERUSER = "ocr"           # POSTGRES_USER of the devclone service: owns the restored objects (--no-owner), like dev's ocr
DEVCLONE_RO_ROLE = "ocr_readonly"    # as on dev: SELECT only
DUMP_IN_CONTAINER = "/tmp/devclone.dump"
CONTAINER_HOST = "host.docker.internal"  # the workstation as seen from a container
LIVE_ENV = "it"
STAGING_SYNC_OVERLAY = ROOT / "deploy" / "staging" / "sync.it.yaml"
_IDENT = re.compile(r"[a-z_][a-z0-9_]*")
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
# query parameters of the source URL that have a libpq variable; any other one is refused rather than silently dropped
_QUERY_TO_LIBPQ = {"sslmode": "PGSSLMODE", "connect_timeout": "PGCONNECT_TIMEOUT"}


def devclone_database() -> str:
    """sync.dev.database of the --profile staging overlay: the one name the sync tools accept in environments/.env.it.staging."""
    data = yaml.safe_load(STAGING_SYNC_OVERLAY.read_text(encoding="utf-8"))
    name = str(data["sync"]["dev"]["database"])
    if not _IDENT.fullmatch(name):
        raise StagingError(f"sync.dev.database {name!r} in {STAGING_SYNC_OVERLAY.name} is not a plain database name")
    return name


LIVE_ENVIRONMENTS = ("metal", "general", "it")  # the live env files the clone's database name must differ from


def live_env_dir(root: Path, override: Path | str | None = None) -> Path:
    """Where the live env files are read: `--live-env-dir` when given (a worktree reads the main checkout's), else <root>/environments."""
    return Path(override) if override is not None else root / "environments"


def live_env_file(root: Path, override: Path | str | None = None) -> Path:
    return live_env_dir(root, override) / f".env.{LIVE_ENV}"


def shown_live_file(override: Path | str | None, env: str = LIVE_ENV) -> str:
    """How a live env file is named in a message: `environments/.env.<env>` by default, the full path with --live-env-dir."""
    return f"environments/.env.{env}" if override is None else (Path(override) / f".env.{env}").as_posix()


def clone_env_file(root: Path) -> Path:
    return root / "environments" / f".env.{LIVE_ENV}.staging"


def clone_sync_file(root: Path) -> Path:
    return root / "environments" / f".env.{LIVE_ENV}.staging.sync"


def dump_file(root: Path) -> Path:
    return state_dir(root) / "devclone.dump"


def _db_name(url: str) -> str:
    return unquote(urlsplit(url).path.lstrip("/"))


def check_live_names(others: dict[str, dict[str, str | None]], target: str) -> None:
    """Refuses when DATABASE_URL or DATABASE_URL_READONLY of another live env file (shown name -> values) names the clone's database."""
    for name, values in others.items():
        for key in ("DATABASE_URL", "DATABASE_URL_READONLY"):
            url = values.get(key)
            if url and _db_name(url) == target:
                raise StagingError(f"{name}: {key} names {target!r}, the clone's own database; refusing to touch a live database")


def clone_source(live: dict[str, str | None], target: str, name: str = f"environments/.env.{LIVE_ENV}") -> tuple[str, str]:
    """(DATABASE_URL_READONLY, BASE_PATH) from the live env file's values, or a refusal. Messages name keys, database names and the
    file (`name`) only, never a URL or a password."""
    ro, base, rw = live.get("DATABASE_URL_READONLY"), live.get("BASE_PATH"), live.get("DATABASE_URL")
    if not ro:
        raise StagingError(f"{name} has no DATABASE_URL_READONLY: clone-dev reads the live database through the read-only role only")
    if not base:
        raise StagingError(f"{name} has no BASE_PATH (the staging dev file needs the live image directory)")
    if rw and rw == ro:
        raise StagingError(f"{name}: DATABASE_URL_READONLY equals DATABASE_URL; refusing to dump through the write-capable URL")
    for key, url in (("DATABASE_URL", rw), ("DATABASE_URL_READONLY", ro)):
        if url and _db_name(url) == target:
            raise StagingError(f"{name}: {key} names {target!r}, the clone's own database; refusing to touch a live database")
    if not _db_name(ro):
        raise StagingError(f"{name}: DATABASE_URL_READONLY names no database")
    return ro, base


def libpq_env(url: str) -> dict[str, str]:
    """The libpq variables of a postgresql URL (any +driver) for a client inside a container: a loopback host becomes
    host.docker.internal, everything else is kept."""
    parts = urlsplit(url)
    if not parts.scheme.startswith("postgresql") or not parts.username or not parts.hostname:
        raise StagingError(f"environments/.env.{LIVE_ENV}: DATABASE_URL_READONLY is not a postgresql URL with a user and a host")
    host = parts.hostname
    env = {
        "PGHOST": CONTAINER_HOST if host in _LOOPBACK_HOSTS else host,
        "PGPORT": str(parts.port or 5432),
        "PGUSER": unquote(parts.username),
        "PGDATABASE": _db_name(url),
    }
    if parts.password:
        env["PGPASSWORD"] = unquote(parts.password)
    for key, value in parse_qsl(parts.query):
        if key not in _QUERY_TO_LIBPQ:
            raise StagingError(f"environments/.env.{LIVE_ENV}: DATABASE_URL_READONLY has the parameter {key!r}, which clone-dev "
                               "does not pass on")
        env[_QUERY_TO_LIBPQ[key]] = value
    env.setdefault("PGCONNECT_TIMEOUT", "15")
    return env


def _exec(env_names: list[str], *command: str) -> list[str]:
    """`docker exec` in the devclone container; each `-e NAME` takes its value from the step's environment (never from argv)."""
    argv = ["docker", "exec"]
    for name in env_names:
        argv += ["-e", name]
    return argv + [DEVCLONE_CONTAINER, *command]


def _psql(db: str, *commands: str) -> list[str]:
    argv = ["psql", "-v", "ON_ERROR_STOP=1", "-U", DEVCLONE_SUPERUSER, "-d", db]
    for command in commands:
        argv += ["-c", command]
    return argv


def clone_cleanup_step() -> Step:
    """Removes the container's copy of the dump (private data). Last step of a run; the tool also runs it, best effort, after a
    failure."""
    return Step("devclone-cleanup", _exec([], "rm", "-f", DUMP_IN_CONTAINER), {})


def clone_steps(cfg: StagingConfig, readonly_url: str, target: str) -> list[Step]:
    """Start devclone, dump the live database (read-only URL, inside the container), copy the dump to state/devclone.dump (it stays
    there when a later step fails), restore into `<target>_new` (a leftover one is dropped first), create ocr_readonly and grant it
    there, and only then swap: drop `target`, rename `<target>_new` to it. A failure before the swap leaves the previous clone, and
    the environments/.env.it.staging that names it, as they were. Last, delete the container's copy of the dump. The tool deletes the
    host copy after a successful run. Inside the container psql and pg_restore use the local socket (trust in the image's
    pg_hba.conf), so they need no password."""
    if not _IDENT.fullmatch(target):
        raise StagingError(f"{target!r} is not a plain database name")
    source = libpq_env(readonly_url)
    ro = DEVCLONE_RO_ROLE
    staged = f"{target}_new"
    # The read-only role's password reaches the session as a custom setting in PGOPTIONS (environment), read with current_setting.
    password_option = {"PGOPTIONS": f"-c staging.ro_password={cfg.values['DEVCLONE_RO_PASSWORD']}"}
    create_role = (f"DO $$BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ro}') THEN CREATE ROLE {ro}; END IF; "
                   f"EXECUTE format('ALTER ROLE {ro} LOGIN PASSWORD %L', current_setting('staging.ro_password')); END$$")
    return [
        Step("devclone-up", compose_stack(cfg) + ["--profile", DEVCLONE_PROFILE, "up", "-d", "--wait", "devclone"], {}),
        Step("devclone-dump", _exec(sorted(source), "pg_dump", "--format=custom", "--no-owner", "--no-privileges",
                                    "--file", DUMP_IN_CONTAINER), source),
        Step("devclone-copy-out", ["docker", "cp", f"{DEVCLONE_CONTAINER}:{DUMP_IN_CONTAINER}", _p(dump_file(cfg.root))], {}),
        Step("devclone-createdb", _exec([], *_psql("postgres", f"DROP DATABASE IF EXISTS {staged} WITH (FORCE)",
                                                    f"CREATE DATABASE {staged}")), {}),
        Step("devclone-restore", _exec([], "pg_restore", "-U", DEVCLONE_SUPERUSER, "-d", staged, "--no-owner", "--no-privileges",
                                       "--exit-on-error", "--single-transaction", DUMP_IN_CONTAINER), {}),
        Step("devclone-readonly", _exec(["PGOPTIONS"], *_psql(
            staged, create_role,
            f"GRANT CONNECT ON DATABASE {staged} TO {ro}",
            f"GRANT USAGE ON SCHEMA public TO {ro}",
            f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {ro}",
            f"GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO {ro}",
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {DEVCLONE_SUPERUSER} IN SCHEMA public GRANT SELECT ON TABLES TO {ro}",
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {DEVCLONE_SUPERUSER} IN SCHEMA public GRANT SELECT ON SEQUENCES TO {ro}",
        )), password_option),
        # the database grant and the default privileges belong to the database, so they survive the rename
        Step("devclone-swap", _exec([], *_psql("postgres", f"DROP DATABASE IF EXISTS {target} WITH (FORCE)",
                                                f"ALTER DATABASE {staged} RENAME TO {target}")), {}),
        clone_cleanup_step(),
    ]


def _env_value(value: str) -> str:
    """A value python-dotenv reads back unchanged: in single quotes (literal) when it has a space or a '#'."""
    if any(c in value for c in "'\"\r\n"):
        raise StagingError("BASE_PATH of the live env file has a quote or a line break; write environments/.env.it.staging by hand")
    return f"'{value}'" if (" " in value or "#" in value) else value


def render_clone_env(cfg: StagingConfig, target: str, base_path: str) -> str:
    """environments/.env.it.staging: the dev side of --profile staging. Both URLs on the dev clone (127.0.0.1, its port), BASE_PATH
    the live one (the files promote only reads it)."""
    port = cfg.values["STAGING_DEVCLONE_PORT"]

    def url(user: str, key: str) -> str:
        return f"postgresql+asyncpg://{user}:{quote(cfg.values[key], safe='')}@127.0.0.1:{port}/{target}"

    return ("# Written by `python -m tools.staging clone-dev` (never commit): the dev side of --profile staging.\n"
            f"APP_ENV={LIVE_ENV}\n"
            f"DATABASE_URL={url(DEVCLONE_SUPERUSER, 'DEVCLONE_PASSWORD')}\n"
            f"DATABASE_URL_READONLY={url(DEVCLONE_RO_ROLE, 'DEVCLONE_RO_PASSWORD')}\n"
            f"BASE_PATH={_env_value(base_path)}\n")


def render_clone_sync(cfg: StagingConfig) -> str:
    """environments/.env.it.staging.sync: the passwords of the staging stack's sync roles (the profile's secrets file)."""
    return ("# Written by `python -m tools.staging clone-dev` (git-ignored, never commit): passwords of the staging sync roles.\n"
            f"SYNC_WRITER_PASSWORD={cfg.values['MEMES_PW_SYNC_W']}\n"
            f"SYNC_READER_PASSWORD={cfg.values['MEMES_PW_SYNC_R']}\n")
