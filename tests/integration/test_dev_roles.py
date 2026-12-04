"""tools.dev_roles + Storage/dev_roles.sql against the TEST database only (ocrdb_test). A throwaway role `dev_roles_t_<hex>`
(never ocr_readonly: roles are global to the server) is created, checked, broken, repaired and dropped with everything granted
to it; the tables and sequences the test creates are dropped too."""
import os
import secrets

import psycopg2
import pytest
from sqlalchemy.engine import make_url

from tools import dev_roles as dr

URL = make_url(os.environ.get("DATABASE_URL", "postgresql+asyncpg://ocr:ocr@localhost:5432/ocrdb_test"))

pytestmark = pytest.mark.skipif(URL.database != "ocrdb_test", reason="runs against the ocrdb_test database only")


def owner_connect():
    conn = psycopg2.connect(host=URL.host, port=URL.port or 5432, user=URL.username, password=URL.password,
                            dbname=URL.database)
    conn.autocommit = True
    return conn


@pytest.fixture
def setup(tmp_path):
    suffix = secrets.token_hex(4)
    role = f"dev_roles_t_{suffix}"
    password = secrets.token_hex(16)
    table = f"dev_roles_t_{suffix}_tbl"
    later_table = f"dev_roles_t_{suffix}_later"
    later_seq = f"dev_roles_t_{suffix}_later_seq"
    host = URL.host
    rw = URL.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    ro = URL.set(drivername="postgresql+asyncpg", username=role, password=password).render_as_string(hide_password=False)
    folder = tmp_path / "envs"
    folder.mkdir()
    (folder / ".env.it").write_text(f"DATABASE_URL={rw}\nDATABASE_URL_READONLY={ro}\n", encoding="utf-8")
    assert host in ("localhost", "127.0.0.1")
    owner = owner_connect()
    with owner.cursor() as cur:
        cur.execute(f'CREATE TABLE "{table}" (id serial PRIMARY KEY, v text)')
    try:
        yield {"role": role, "password": password, "table": table, "later_table": later_table, "later_seq": later_seq,
               "argv": ["--env", "it", "--live-env-dir", str(folder)], "owner": owner}
    finally:
        with owner.cursor() as cur:
            for name in (table, later_table):
                cur.execute(f'DROP TABLE IF EXISTS "{name}"')
            cur.execute(f'DROP SEQUENCE IF EXISTS "{later_seq}"')
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
            if cur.fetchone():
                cur.execute(f'DROP OWNED BY "{role}"')  # grants and default privileges in this database, and CONNECT
                cur.execute(f'DROP ROLE "{role}"')
        owner.close()


def run(setup, *extra, capsys):
    code = dr.main(setup["argv"] + list(extra), environ={})
    out = capsys.readouterr()
    assert setup["password"] not in out.out + out.err
    return code, out.out


def test_apply_check_break_repair_and_default_privileges(setup, capsys):
    role, table = setup["role"], setup["table"]

    code, out = run(setup, capsys=capsys)
    assert code == 0, out
    assert f"{role} on it:" in out and "read-only ok" in out
    code, out = run(setup, "--check", capsys=capsys)
    assert code == 0, out

    # the role really reads and cannot write
    ro = psycopg2.connect(host=URL.host, port=URL.port or 5432, user=role, password=setup["password"], dbname=URL.database)
    try:
        with ro.cursor() as cur:
            cur.execute(f'SELECT count(*) FROM "{table}"')
            cur.execute(f'SELECT last_value FROM "{table}_id_seq"')
            with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute(f'INSERT INTO "{table}" (v) VALUES (%s)', ("x",))
        ro.rollback()
    finally:
        ro.close()

    # a write grant is found, by name
    with setup["owner"].cursor() as cur:
        cur.execute(f'GRANT INSERT ON "{table}" TO "{role}"')
        cur.execute(f'GRANT USAGE ON SEQUENCE "{table}_id_seq" TO "{role}"')
    code, out = run(setup, "--check", capsys=capsys)
    assert code == 1
    assert f"table {table}: has INSERT" in out
    assert f"sequence {table}_id_seq: has USAGE" in out

    # a re-run restores exactly read-only
    code, out = run(setup, capsys=capsys)
    assert code == 0, out

    # objects created later by the owner are readable through the default privileges
    with setup["owner"].cursor() as cur:
        cur.execute(f'CREATE TABLE "{setup["later_table"]}" (v text)')
        cur.execute(f'CREATE SEQUENCE "{setup["later_seq"]}"')
        cur.execute("SELECT has_table_privilege(%s, %s, 'SELECT'), has_table_privilege(%s, %s, 'INSERT'), "
                    "has_sequence_privilege(%s, %s, 'SELECT'), has_sequence_privilege(%s, %s, 'USAGE')",
                    (role, setup["later_table"], role, setup["later_table"], role, setup["later_seq"], role,
                     setup["later_seq"]))
        assert cur.fetchone() == (True, False, True, False)
    code, out = run(setup, "--check", capsys=capsys)
    assert code == 0, out


def test_an_existing_role_keeps_its_password(setup, capsys):
    assert run(setup, capsys=capsys)[0] == 0
    # second apply with a different password in the env file: the role's password is left alone
    env_file = setup["argv"][-1] + "/.env.it"
    text = open(env_file, encoding="utf-8").read().replace(setup["password"], "another-password-0123")
    open(env_file, "w", encoding="utf-8").write(text)
    code = dr.main(setup["argv"], environ={})
    capsys.readouterr()
    assert code == 2  # the check cannot log in with the other password: the stored one was not changed
    ro = psycopg2.connect(host=URL.host, port=URL.port or 5432, user=setup["role"], password=setup["password"],
                          dbname=URL.database)
    ro.close()


def _owner_privileges(cur, table):
    cur.execute("SELECT has_table_privilege(current_user, %s, 'INSERT'), has_table_privilege(current_user, %s, 'DELETE'), "
                "has_schema_privilege(current_user, 'public', 'CREATE'), "
                "(SELECT array_agg(defaclacl::text ORDER BY oid) FROM pg_default_acl)", (table, table))
    return cur.fetchone()


def test_the_sql_refuses_the_connecting_role(setup):
    """A by-hand `psql -v role=ocr` must not revoke the owner's own write privileges: the DO block aborts, nothing changes."""
    owner, table = setup["owner"], setup["table"]
    with owner.cursor() as cur:
        before = _owner_privileges(cur, table)
        cur.execute("SELECT current_user")
        me = cur.fetchone()[0]
    conn = psycopg2.connect(host=URL.host, port=URL.port or 5432, user=URL.username, password=URL.password, dbname=URL.database)
    try:
        with pytest.raises(psycopg2.errors.RaiseException, match="connecting role"):
            dr.apply(conn, me, None)
    finally:
        conn.close()
    with owner.cursor() as cur:
        assert _owner_privileges(cur, table) == before


def test_the_sql_refuses_a_superuser_role(setup):
    owner, table = setup["owner"], setup["table"]
    with owner.cursor() as cur:
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        if not cur.fetchone()[0]:
            pytest.skip("the test user cannot create a superuser")
        su = setup["role"] + "_su"
        cur.execute(f'CREATE ROLE "{su}" SUPERUSER NOLOGIN')
        before = _owner_privileges(cur, table)
    conn = psycopg2.connect(host=URL.host, port=URL.port or 5432, user=URL.username, password=URL.password, dbname=URL.database)
    try:
        with pytest.raises(psycopg2.errors.RaiseException, match="superuser"):
            dr.apply(conn, su, None)
    finally:
        conn.close()
        with owner.cursor() as cur:
            cur.execute(f'DROP OWNED BY "{su}"')
            cur.execute(f'DROP ROLE "{su}"')
    with owner.cursor() as cur:
        assert _owner_privileges(cur, table) == before


def test_check_without_the_role_is_a_connection_error(setup, capsys):
    code, _ = run(setup, "--check", capsys=capsys)
    assert code == 2
