"""The read-only role of a DEV database (DATABASE_URL_READONLY, `ocr_readonly`): apply Storage/dev_roles.sql, or check it.

    python -m tools.dev_roles --env {metal,general,it}            apply Storage/dev_roles.sql (owner connection from
                                                                  DATABASE_URL, one transaction), then the check
    python -m tools.dev_roles --env {metal,general,it} --check    read only: connects with DATABASE_URL_READONLY and checks that
                                                                  the role reads every table and sequence in public and can write
                                                                  nothing
    [--live-env-dir DIR]                                          where the env files are (default <repo>/environments); from a
                                                                  worktree, DIR = <main checkout>/environments

DATABASE_URL and DATABASE_URL_READONLY are read from environments/.env.<env> into a dict (python-dotenv), never into os.environ;
the role name and its password (used only when the role is created) come from DATABASE_URL_READONLY. Nothing prints a URL or a
password. Refuses (exit 2) unless the database is a dev database: APP_STAGE (shell or env file) is not `prod` and both URLs
point at a loopback host. Exit 0 read-only ok, 1 problems (one line each, object names only), 2 configuration or connection error.

Dev only, deliberately not an Alembic migration (migrations also run on staging and prod, where the role does not exist).
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

ROOT = Path(__file__).resolve().parent.parent
SQL_FILE = ROOT / "Storage" / "dev_roles.sql"
ENVS = ("metal", "general", "it")

TABLE_WRITES = ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
TABLE_WRITES_PG17 = TABLE_WRITES + ("MAINTAIN",)
SEQUENCE_WRITES = ("USAGE", "UPDATE")
# Relation kinds that GRANT ... ON ALL TABLES covers: tables, partitioned tables, views, materialized views, foreign tables.
TABLE_KINDS = ("r", "p", "v", "m", "f")


class ConfigError(Exception):
    """A refusal or a configuration problem (exit 2). The message never contains a URL or a password."""


@dataclass(frozen=True)
class DbUrl:
    host: str
    port: int
    username: str
    password: str | None
    database: str


@dataclass(frozen=True)
class Config:
    env: str
    write: DbUrl
    read: DbUrl

    @property
    def role(self) -> str:
        return self.read.username


@dataclass
class CheckResult:
    tables: int
    sequences: int
    problems: list[str] = field(default_factory=list)


# --- configuration ---------------------------------------------------------------------------------------------------------

def _shown_env_file(env: str, live_env_dir: str | None) -> str:
    return f"environments/.env.{env}" if live_env_dir is None else (Path(live_env_dir) / f".env.{env}").as_posix()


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


def _parse_url(key: str, raw: str | None, shown: str) -> DbUrl:
    if not raw or not raw.strip():
        raise ConfigError(f"{shown} has no {key}")
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError
    try:
        url = make_url(raw.strip())
    except (ArgumentError, ValueError):
        raise ConfigError(f"{key} in {shown} is not a database URL") from None
    if not url.drivername.startswith("postgresql"):
        raise ConfigError(f"{key} in {shown} is not a postgresql URL")
    if not _is_loopback(url.host):
        raise ConfigError(f"{key} in {shown} does not point at a loopback host: tools.dev_roles runs on the local dev "
                          f"databases only")
    if not url.username or not url.database:
        raise ConfigError(f"{key} in {shown} has no user or no database name")
    return DbUrl(host=url.host, port=url.port or 5432, username=url.username, password=url.password, database=url.database)


def _is_prod(stage: str | None) -> bool:
    return (stage or "").strip().lower() == "prod"


def load_config(env: str, root: Path, live_env_dir: str | None, *, environ: Mapping[str, str]) -> Config:
    from dotenv import dotenv_values

    if _is_prod(environ.get("APP_STAGE")):
        raise ConfigError("APP_STAGE is prod in this shell: tools.dev_roles runs on dev databases only")
    folder = Path(live_env_dir) if live_env_dir is not None else root / "environments"
    if live_env_dir is not None and not folder.is_dir():
        raise ConfigError(f"--live-env-dir {folder.as_posix()} is not a directory")
    shown = _shown_env_file(env, live_env_dir)
    path = folder / f".env.{env}"
    if not path.is_file():
        raise ConfigError(f"{shown} does not exist")
    values = dotenv_values(path)
    if _is_prod(values.get("APP_STAGE")):
        raise ConfigError(f"{shown} sets APP_STAGE=prod: tools.dev_roles runs on dev databases only")
    write = _parse_url("DATABASE_URL", values.get("DATABASE_URL"), shown)
    read = _parse_url("DATABASE_URL_READONLY", values.get("DATABASE_URL_READONLY"), shown)
    if (write.host, write.port, write.database) != (read.host, read.port, read.database):
        raise ConfigError(f"DATABASE_URL and DATABASE_URL_READONLY in {shown} do not name the same database")
    if write.username == read.username:
        raise ConfigError(f"DATABASE_URL and DATABASE_URL_READONLY in {shown} use the same user")
    return Config(env=env, write=write, read=read)


def connect_params(url: DbUrl) -> dict:
    """Keyword parameters for psycopg2.connect (no DSN string carrying the password around)."""
    return {"host": url.host, "port": url.port, "user": url.username, "password": url.password, "dbname": url.database}


def _psycopg2_connect(params: dict):
    import psycopg2
    return psycopg2.connect(**params)


# --- apply -----------------------------------------------------------------------------------------------------------------

def render_sql(text: str) -> str:
    """psql variables `:'name'` become psycopg2 parameters `%(name)s`; every other `%` is escaped."""
    return re.sub(r"(?<!:):'(\w+)'", r"%(\1)s", text.replace("%", "%%"))


def apply(conn, role: str, password: str | None) -> None:
    """Runs Storage/dev_roles.sql in one transaction (rolled back on any error)."""
    sql = render_sql(SQL_FILE.read_text(encoding="utf-8"))
    try:
        with conn.cursor() as cur:
            cur.execute(sql, {"role": role, "ro_password": password or ""})
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# --- check -----------------------------------------------------------------------------------------------------------------

def object_problems(tables, sequences) -> list[str]:
    """`tables`/`sequences`: (name, {privilege: has it}) with SELECT plus the write privileges."""
    problems = []
    for kind, rows in (("table", tables), ("sequence", sequences)):
        for name, privileges in rows:
            if not privileges.get("SELECT"):
                problems.append(f"{kind} {name}: missing SELECT")
            problems.extend(f"{kind} {name}: has {p}" for p, held in privileges.items() if p != "SELECT" and held)
    return problems


def role_problems(*, role_flags: Mapping[str, bool] | None, schema_create: bool, database_create: bool,
                  default_privileges: set[tuple[str, str]]) -> list[str]:
    """`default_privileges`: (object type 'r' tables | 'S' sequences | ..., privilege) granted to the role in schema public."""
    if role_flags is None:
        return ["role does not exist"]
    problems = []
    if role_flags.get("rolsuper"):
        problems.append("role is a superuser")
    if role_flags.get("rolcreaterole"):
        problems.append("role can create roles")
    if role_flags.get("rolcreatedb"):
        problems.append("role can create databases")
    if schema_create:
        problems.append("has CREATE on schema public")
    if database_create:
        problems.append("has CREATE on the database")
    names = {"r": "tables", "S": "sequences", "f": "functions", "T": "types", "n": "schemas"}
    for objtype in ("r", "S"):
        if (objtype, "SELECT") not in default_privileges:
            problems.append(f"default privileges: missing SELECT on {names[objtype]}")
    for objtype, privilege in sorted(default_privileges):
        if privilege != "SELECT" and objtype in ("r", "S"):
            problems.append(f"default privileges: grant {privilege} on {names[objtype]}")
    return problems


def check(conn, role: str) -> CheckResult:
    """Read only. Uses has_*_privilege(role, ...), so it also counts privileges held through PUBLIC or role membership."""
    with conn.cursor() as cur:
        cur.execute("SELECT current_setting('server_version_num')::int")
        table_writes = TABLE_WRITES_PG17 if cur.fetchone()[0] >= 170000 else TABLE_WRITES
        cur.execute("SELECT rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = %s", (role,))
        row = cur.fetchone()
        if row is None:
            return CheckResult(0, 0, role_problems(role_flags=None, schema_create=False, database_create=False,
                                                   default_privileges=set()))
        flags = dict(zip(("rolsuper", "rolcreaterole", "rolcreatedb"), row))

        table_privs = ("SELECT",) + table_writes
        cols = ", ".join(f"has_table_privilege(%(role)s, c.oid, '{p}')" for p in table_privs)
        cur.execute(f"SELECT c.relname, {cols} FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    f"WHERE n.nspname = 'public' AND c.relkind = ANY(%(kinds)s) ORDER BY c.relname",
                    {"role": role, "kinds": list(TABLE_KINDS)})
        tables = [(r[0], dict(zip(table_privs, r[1:]))) for r in cur.fetchall()]

        seq_privs = ("SELECT",) + SEQUENCE_WRITES
        cols = ", ".join(f"has_sequence_privilege(%(role)s, c.oid, '{p}')" for p in seq_privs)
        cur.execute(f"SELECT c.relname, {cols} FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    f"WHERE n.nspname = 'public' AND c.relkind = 'S' ORDER BY c.relname", {"role": role})
        sequences = [(r[0], dict(zip(seq_privs, r[1:]))) for r in cur.fetchall()]

        cur.execute("SELECT has_schema_privilege(%(role)s, 'public', 'CREATE'), "
                    "has_database_privilege(%(role)s, current_database(), 'CREATE')", {"role": role})
        schema_create, database_create = cur.fetchone()

        cur.execute("SELECT d.defaclobjtype::text, a.privilege_type FROM pg_default_acl d "
                    "JOIN pg_namespace n ON n.oid = d.defaclnamespace CROSS JOIN LATERAL aclexplode(d.defaclacl) a "
                    "WHERE n.nspname = 'public' AND a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)", (role,))
        default_privileges = {(r[0], r[1]) for r in cur.fetchall()}
    conn.rollback()  # end the read transaction

    problems = role_problems(role_flags=flags, schema_create=schema_create, database_create=database_create,
                             default_privileges=default_privileges)
    problems += object_problems(tables, sequences)
    return CheckResult(len(tables), len(sequences), problems)


def format_report(role: str, env: str, result: CheckResult) -> tuple[list[str], int]:
    head = f"{role} on {env}: {result.tables} tables, {result.sequences} sequences"
    if not result.problems:
        return [f"{head}, read-only ok"], 0
    return [*result.problems, f"{head}, {len(result.problems)} problems"], 1


# --- CLI -------------------------------------------------------------------------------------------------------------------

def _db_error(exc: Exception) -> str:
    """The primary message of a database error only: no statement text or context (a CREATE ROLE ... PASSWORD would show)."""
    diag = getattr(exc, "diag", None)
    primary = getattr(diag, "message_primary", None) if diag is not None else None
    if primary:
        return primary
    first = str(exc).strip().splitlines()
    return first[0] if first else type(exc).__name__


def main(argv: list[str] | None = None, *, root: Path = ROOT, environ: Mapping[str, str] | None = None,
         connect: Callable[[dict], object] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.dev_roles", description=__doc__.split("\n\n")[0])
    parser.add_argument("--env", required=True, choices=ENVS)
    parser.add_argument("--check", action="store_true", help="read only: check the role, change nothing")
    parser.add_argument("--live-env-dir", default=None, metavar="DIR",
                        help="folder holding the .env.<env> files (default <repo>/environments)")
    args = parser.parse_args(argv)
    environ = os.environ if environ is None else environ
    connect = connect or _psycopg2_connect

    try:
        cfg = load_config(args.env, root, args.live_env_dir, environ=environ)
    except ConfigError as exc:
        print(f"tools.dev_roles: {exc}", file=sys.stderr)
        return 2

    if not args.check:
        try:
            conn = connect(connect_params(cfg.write))
        except Exception as exc:  # noqa: BLE001 - any connection failure is a configuration error here
            print(f"tools.dev_roles: cannot connect with DATABASE_URL on {args.env}: {_db_error(exc)}", file=sys.stderr)
            return 2
        try:
            apply(conn, cfg.role, cfg.read.password)
        except Exception as exc:  # noqa: BLE001
            print(f"tools.dev_roles: Storage/dev_roles.sql failed on {args.env} (rolled back): {_db_error(exc)}",
                  file=sys.stderr)
            return 2
        finally:
            conn.close()
        print(f"tools.dev_roles: applied Storage/dev_roles.sql for {cfg.role} on {args.env}")

    try:
        conn = connect(connect_params(cfg.read))
    except Exception as exc:  # noqa: BLE001
        print(f"tools.dev_roles: cannot connect with DATABASE_URL_READONLY on {args.env}: {_db_error(exc)}",
              file=sys.stderr)
        return 2
    try:
        result = check(conn, cfg.role)
    except Exception as exc:  # noqa: BLE001
        print(f"tools.dev_roles: the check failed on {args.env}: {_db_error(exc)}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    lines, code = format_report(cfg.role, args.env, result)
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())
