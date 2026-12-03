"""Pure parts of the local staging stack tool (A0, `python -m tools.staging`): the env file (keys, defaults, parsing, rendering) and
the argument lists of every step. Nothing here runs a process, opens a socket or writes a file; tools/staging.py does that.

A step is (name, argv, env): `env` holds only what the step adds to the environment (passwords travel there, never in argv). The
stack is environment `it` with the prod files deploy/prod/compose.yaml and deploy/prod/edge/compose.yaml plus the overlays under
deploy/staging (see deploy/staging/README.md). New services add their steps here (`up_steps` keeps the order)."""
from __future__ import annotations

import ipaddress
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "deploy" / "staging" / "env" / "staging.env.example"

STACK_PROJECT = "memes-staging-it"
EDGE_PROJECT = "memes-staging-edge"
EDGE_NETWORK = "memes-staging-edge"
EDGE_SUBNET = "172.30.10.0/24"
PROJECT_SUBNET = "172.31.13.0/24"
DB_CONTAINER = f"{STACK_PROJECT}-db-1"  # compose's name for the first container of service db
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
PASSWORD_RE = re.compile(r"[A-Za-z0-9+/=_.~-]{24,}")
SECRET_KEYS = frozenset(PASSWORD_KEYS + ("POSTGRES_PASSWORD", "DATABASE_URL", "DATABASE_URL_OWNER"))

# Directories under deploy/staging/state/ (git-ignored). files/images/ is filled by the sync files promote, not by this tool; files/ is ONE
# mount of the ssh host holding images/, work/ and retired/, because the gate renames from work/ into images/ and a rename across two bind
# mounts fails (EXDEV). host-keys/ keeps the host's sshd keys across container recreation. The Postgres data is the named volume
# staging_pgdata (compose.staging.yaml), not a directory here.
STATE_SUBDIRS = ("pgconf", "files/images", "files/work", "files/retired", "bug-reports", "logs/backend", "logs/postgres", "logs/caddy",
                 "web", "web-unused", "keys", "host-keys")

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


def init_values(root: Path, existing: dict[str, str], lan_ip: str | None) -> tuple[dict[str, str], set[str]]:
    """The full value set: every existing value is kept; missing keys get their default (fixed values of the example, ports,
    fresh passwords, absolute state paths). Returns the values and the keys that were added. `lan_ip` (validated) replaces the LAN
    keys; without it they stay as they were."""
    state = state_dir(root).as_posix()
    defaults = parse_env(EXAMPLE.read_text(encoding="utf-8"))
    defaults.update({key: str(port) for key, port in PORT_DEFAULTS.items()})
    defaults.update({key: new_password() for key in PASSWORD_KEYS + ("POSTGRES_PASSWORD",)})
    defaults.update({
        "STAGING_STATE_DIR": state,
        "IMAGES_DIR": f"{state}/files/images",
        "BUG_REPORTS_DIR": f"{state}/bug-reports",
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


def up_steps(cfg: StagingConfig) -> list[Step]:
    root = cfg.root
    stack, edge = compose_stack(cfg), compose_edge(cfg)
    passwords = {key: cfg.values[key] for key in PASSWORD_KEYS}
    return [
        Step("build-backend", ["docker", "build", "-f", _p(root / "Dockerfile.backend"), "-t", BACKEND_IMAGE, _p(root)], {}),
        Step("build-migrate", ["docker", "build", "-f", _p(root / "Dockerfile.migrate"), "-t", MIGRATE_IMAGE, _p(root)], {}),
        Step("render-pgconf", _provision(cfg, "render", "it", cfg.values["PGCONF_DIR"]), _provision_env(cfg)),
        Step("db-up", stack + ["up", "-d", "--wait", "db"], {}),
        Step("provision-apply", _provision(cfg, "apply", "it"), {**_provision_env(cfg), **passwords}),
        Step("migrate", stack + ["--profile", "ops", "run", "--rm", "migrate"], {}),
        Step("provision-grants", _provision(cfg, "grants", "it"), _provision_env(cfg)),
        # The prod SPA of `it`: VITE_STAGE=prod hides the dev-only features; the API is same-origin behind Caddy (empty base URL).
        Step("build-web", ["pnpm", "--dir", _p(root / "Frontend" / "memes-frontend"), "run", "build",
                           "--outDir", _p(cfg.state / "web"), "--emptyOutDir"],
             {"VITE_STAGE": "prod", "VITE_BACKEND_API_URL": ""}),
        Step("stack-up", stack + ["up", "-d", "--wait", "db", "backend", "metrics"], {}),
        Step("edge-up", edge + ["up", "-d", "--wait"], {}),
        # The VPS-like ssh host (deploy/staging/host); --build so a changed entrypoint is picked up.
        Step("host-up", stack + ["up", "-d", "--build", "--wait", "host"], {}),
    ]


def keygen_steps(root: Path) -> list[Step]:
    """ssh-keygen for every role whose private key is missing in state/keys/ (an existing key is never replaced)."""
    keys = state_dir(root) / "keys"
    return [Step(f"keygen-{name}", ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"{SSH_ALIASES[name][0]}-{name}",
                                    "-f", _p(keys / name)], {})
            for name in KEY_NAMES if not (keys / name).exists()]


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
    """Edge first (it uses the network the stack project owns), then the stack. `volumes` adds -v (reset only)."""
    tail = ["down", "-v"] if volumes else ["down"]
    return [
        Step("edge-down", compose_edge(cfg) + tail, {}),
        Step("stack-down", compose_stack(cfg) + ["--profile", "ops"] + tail, {}),
    ]


def status_steps(cfg: StagingConfig) -> list[Step]:
    return [
        Step("stack-status", compose_stack(cfg) + ["ps", "-a"], {}),
        Step("edge-status", compose_edge(cfg) + ["ps", "-a"], {}),
    ]


def summary(cfg: StagingConfig) -> list[str]:
    """What status and init print: addresses and ports, never a secret."""
    v = cfg.values
    lines = [
        f"web and API: https://localhost:{v['STAGING_HTTPS_PORT']}",
        f"projects: {STACK_PROJECT} (db, backend, metrics, host), {EDGE_PROJECT} (caddy); network {EDGE_NETWORK} {EDGE_SUBNET}",
        f"staging db on 127.0.0.1:{v['PG_PORT']}; ssh host on 127.0.0.1:{v['STAGING_SSH_PORT']}; reserved: dev clone "
        f"{v['STAGING_DEVCLONE_PORT']}, sync tunnel {v['STAGING_TUNNEL_PORT']}",
    ]
    if cfg.lan_ip:
        lines.insert(1, f"LAN: https://{cfg.lan_ip}:{v['STAGING_HTTPS_PORT']}")
    return lines
