"""tools.dev_roles: the parts that need no database (env loading, the dev-database guard, SQL rendering, the check report).
Fake env files in a temporary directory only: the real environments/.env.* files are never read, no database is opened."""
import pytest

from tools import dev_roles as dr

RW = "postgresql+asyncpg://ocr:write-secret-0123456789@localhost:5432/ocrdb_it"
RO = "postgresql+asyncpg://ocr_readonly:read-secret-0123456789@localhost:5432/ocrdb_it"
SECRETS = ("write-secret-0123456789", "read-secret-0123456789")


def env_dir(tmp_path, env="it", **values):
    values = {"DATABASE_URL": RW, "DATABASE_URL_READONLY": RO, **values}
    folder = tmp_path / "environments"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f".env.{env}").write_text("".join(f"{k}={v}\n" for k, v in values.items() if v is not None), encoding="utf-8")
    return folder


class FakeConnect:
    """Records which connection parameters were used; never opens anything."""

    def __init__(self):
        self.calls = []

    def __call__(self, params):
        self.calls.append(params)
        raise AssertionError("no database in the unit tests")


# --- env loading -----------------------------------------------------------------------------------------------------------

def test_load_reads_both_urls_into_a_dict_without_touching_os_environ(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL_READONLY", raising=False)
    env_dir(tmp_path)
    cfg = dr.load_config("it", tmp_path, None, environ={})
    assert cfg.role == "ocr_readonly"
    assert cfg.write.database == cfg.read.database == "ocrdb_it"
    assert cfg.read.password == "read-secret-0123456789"
    import os
    assert "DATABASE_URL_READONLY" not in os.environ


def test_load_uses_live_env_dir(tmp_path):
    folder = env_dir(tmp_path / "main", env="metal")
    cfg = dr.load_config("metal", tmp_path / "worktree", str(folder), environ={})
    assert cfg.role == "ocr_readonly"


def test_load_refuses_a_missing_live_env_dir(tmp_path):
    with pytest.raises(dr.ConfigError, match="not a directory"):
        dr.load_config("it", tmp_path, str(tmp_path / "nope"), environ={})


def test_load_refuses_a_missing_env_file(tmp_path):
    (tmp_path / "environments").mkdir()
    with pytest.raises(dr.ConfigError, match=r"environments/\.env\.general"):
        dr.load_config("general", tmp_path, None, environ={})


@pytest.mark.parametrize("key", ["DATABASE_URL", "DATABASE_URL_READONLY"])
def test_load_refuses_a_missing_url(tmp_path, key):
    env_dir(tmp_path, **{key: None})
    with pytest.raises(dr.ConfigError, match=key):
        dr.load_config("it", tmp_path, None, environ={})


def test_load_refuses_urls_of_different_databases(tmp_path):
    env_dir(tmp_path, DATABASE_URL_READONLY=RO.replace("ocrdb_it", "ocrdb_other"))
    with pytest.raises(dr.ConfigError, match="same database"):
        dr.load_config("it", tmp_path, None, environ={})


def test_load_refuses_a_read_only_role_equal_to_the_owner(tmp_path):
    env_dir(tmp_path, DATABASE_URL_READONLY=RW)
    with pytest.raises(dr.ConfigError, match="same user"):
        dr.load_config("it", tmp_path, None, environ={})


def test_load_refuses_a_url_that_does_not_parse(tmp_path):
    env_dir(tmp_path, DATABASE_URL="not a url")
    with pytest.raises(dr.ConfigError, match="DATABASE_URL"):
        dr.load_config("it", tmp_path, None, environ={})


# --- dev-database guard ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "127.0.0.2", "[::1]"])
def test_loopback_hosts_are_accepted(tmp_path, host):
    env_dir(tmp_path, DATABASE_URL=RW.replace("localhost", host), DATABASE_URL_READONLY=RO.replace("localhost", host))
    assert dr.load_config("it", tmp_path, None, environ={}).role == "ocr_readonly"


@pytest.mark.parametrize("key", ["DATABASE_URL", "DATABASE_URL_READONLY"])
@pytest.mark.parametrize("host", ["db.example.org", "10.0.0.5", "192.168.1.20", "ocr-db"])
def test_non_loopback_hosts_are_refused(tmp_path, key, host):
    url = RW if key == "DATABASE_URL" else RO
    env_dir(tmp_path, **{key: url.replace("localhost", host)})
    with pytest.raises(dr.ConfigError, match="loopback"):
        dr.load_config("it", tmp_path, None, environ={})


def test_a_url_without_host_is_refused(tmp_path):
    env_dir(tmp_path, DATABASE_URL="postgresql+asyncpg://ocr:x@/ocrdb_it")
    with pytest.raises(dr.ConfigError, match="loopback"):
        dr.load_config("it", tmp_path, None, environ={})


@pytest.mark.parametrize("stage", ["prod", "PROD", " prod "])
def test_app_stage_prod_in_the_shell_is_refused(tmp_path, stage):
    env_dir(tmp_path)
    with pytest.raises(dr.ConfigError, match="APP_STAGE"):
        dr.load_config("it", tmp_path, None, environ={"APP_STAGE": stage})


def test_app_stage_prod_in_the_env_file_is_refused(tmp_path):
    env_dir(tmp_path, APP_STAGE="prod")
    with pytest.raises(dr.ConfigError, match="APP_STAGE"):
        dr.load_config("it", tmp_path, None, environ={})


def test_main_exits_2_on_a_config_error_without_printing_secrets_or_connecting(tmp_path, capsys):
    env_dir(tmp_path, DATABASE_URL=RW.replace("localhost", "db.example.org"))
    connect = FakeConnect()
    assert dr.main(["--env", "it"], root=tmp_path, environ={}, connect=connect) == 2
    assert dr.main(["--env", "it", "--check"], root=tmp_path, environ={}, connect=connect) == 2
    assert connect.calls == []
    out = capsys.readouterr()
    assert "loopback" in out.err
    for secret in SECRETS:
        assert secret not in out.out + out.err


def test_main_rejects_an_unknown_env(tmp_path):
    with pytest.raises(SystemExit):
        dr.main(["--env", "prod"], root=tmp_path, environ={}, connect=FakeConnect())


def test_connection_parameters_are_keywords_not_a_dsn(tmp_path):
    env_dir(tmp_path)
    cfg = dr.load_config("it", tmp_path, None, environ={})
    params = dr.connect_params(cfg.read)
    assert params == {"host": "localhost", "port": 5432, "user": "ocr_readonly", "password": "read-secret-0123456789",
                      "dbname": "ocrdb_it"}


# --- SQL rendering ---------------------------------------------------------------------------------------------------------

def test_render_sql_turns_psql_variables_into_psycopg2_parameters():
    rendered = dr.render_sql("SET LOCAL a = :'role';\nSELECT x::int, format('%I', y);\nSET LOCAL b = :'ro_password';\n")
    assert rendered == "SET LOCAL a = %(role)s;\nSELECT x::int, format('%%I', y);\nSET LOCAL b = %(ro_password)s;\n"


def test_the_tracked_sql_file_has_no_password_and_only_the_two_parameters():
    import re
    text = dr.SQL_FILE.read_text(encoding="utf-8")
    assert set(re.findall(r"(?<!:):'(\w+)'", text)) == {"role", "ro_password"}
    assert "PASSWORD %L" in text  # the password only through the parameter
    assert "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON SEQUENCES" in text


# --- check report ----------------------------------------------------------------------------------------------------------

def test_report_ok():
    result = dr.CheckResult(tables=12, sequences=3, problems=[])
    lines, code = dr.format_report("ocr_readonly", "metal", result)
    assert lines == ["ocr_readonly on metal: 12 tables, 3 sequences, read-only ok"]
    assert code == 0


def test_report_problems_one_line_each_and_exit_1():
    result = dr.CheckResult(tables=2, sequences=1, problems=["table images: has INSERT", "sequence s_id_seq: missing SELECT"])
    lines, code = dr.format_report("ocr_readonly", "it", result)
    assert lines[:2] == ["table images: has INSERT", "sequence s_id_seq: missing SELECT"]
    assert lines[-1] == "ocr_readonly on it: 2 tables, 1 sequences, 2 problems"
    assert code == 1


def test_problems_from_privilege_rows():
    tables = [("images", {"SELECT": True, "INSERT": True, "UPDATE": False}), ("tags", {"SELECT": False, "INSERT": False})]
    sequences = [("s_id_seq", {"SELECT": True, "USAGE": True, "UPDATE": False})]
    problems = dr.object_problems(tables, sequences)
    assert problems == ["table images: has INSERT", "table tags: missing SELECT", "sequence s_id_seq: has USAGE"]


def test_problems_from_role_schema_and_default_privileges():
    problems = dr.role_problems(
        role_flags={"rolsuper": True, "rolcreaterole": False, "rolcreatedb": False},
        schema_create=True, database_create=False,
        default_privileges={("r", "SELECT"), ("r", "INSERT")})
    assert problems == ["role is a superuser", "has CREATE on schema public",
                        "default privileges: missing SELECT on sequences", "default privileges: grant INSERT on tables"]


def test_problems_for_a_missing_role():
    assert dr.role_problems(role_flags=None, schema_create=False, database_create=False, default_privileges=set()) == [
        "role does not exist"]
