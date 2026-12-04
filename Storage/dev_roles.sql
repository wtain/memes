-- Storage/dev_roles.sql: the read-only role of a DEV database (DATABASE_URL_READONLY, role ocr_readonly by default).
--
-- Dev only. This is deliberately NOT an Alembic migration: migrations also run on staging and prod, where this role does not
-- exist (prod roles come from the generated deploy/prod/sql/roles.<env>.sql). Normally applied with
--     python -m tools.dev_roles --env {metal,general,it}           (runs this file in one transaction, then the check)
--     python -m tools.dev_roles --env {metal,general,it} --check   (read only)
-- By hand, for a role that already exists (one transaction, as the database owner; give the owner's password through
-- PGPASSWORD or ~/.pgpass, never on the command line):
--     psql -X -1 -v ON_ERROR_STOP=1 -v role=ocr_readonly -v ro_password= -f Storage/dev_roles.sql -h localhost -p <port> -U ocr -d <db>
-- Creating the role needs its password: use tools.dev_roles, which passes it as a query parameter, not in an argument list.
--
-- Refuses (aborts, nothing changed) a role that is the connecting role or a superuser.
-- Idempotent: a re-run restores exactly read-only. It
--   (a) creates the role LOGIN if it is missing; the password comes only from the parameter ro_password and is used only
--       when the role is created (an existing role keeps its password); it never appears in this file or in any output;
--   (b) grants CONNECT on the current database, USAGE on schema public, SELECT on every table and sequence in public, and
--       default privileges SELECT on future tables and sequences;
--   (c) revokes every other privilege on public tables (INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, and MAINTAIN
--       on PostgreSQL 17+) and sequences (USAGE, UPDATE), in the default privileges too, and CREATE on the schema and the
--       database.
-- ALTER DEFAULT PRIVILEGES applies only to objects created later BY THE ROLE RUNNING THIS SCRIPT. Run it as the owner that
-- runs the migrations (the user of DATABASE_URL, `ocr`), otherwise new tables would not be readable.
--
-- Parameters (psql variables, or psycopg2 parameters through tools.dev_roles): role, ro_password. SET LOCAL keeps them for
-- this transaction only, so the script must run in one transaction (psql -1).
SET LOCAL dev_roles.role = :'role';
SET LOCAL dev_roles.ro_password = :'ro_password';

DO $dev_roles$
DECLARE
    r text := current_setting('dev_roles.role');
    pw text := current_setting('dev_roles.ro_password', true);
    table_writes text := 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'
        || CASE WHEN current_setting('server_version_num')::int >= 170000 THEN ', MAINTAIN' ELSE '' END;
BEGIN
    IF coalesce(r, '') = '' THEN
        RAISE EXCEPTION 'dev_roles.sql: the role name is empty';
    END IF;
    -- Never the owner itself (a by-hand `-v role=ocr` would revoke its own write privileges) nor any superuser.
    IF r = current_user OR r = session_user THEN
        RAISE EXCEPTION 'dev_roles.sql: role % is the connecting role; give the read-only role (ocr_readonly)', r;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r AND rolsuper) THEN
        RAISE EXCEPTION 'dev_roles.sql: role % is a superuser; give the read-only role (ocr_readonly)', r;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
        IF coalesce(pw, '') = '' THEN
            RAISE EXCEPTION 'dev_roles.sql: role % does not exist and no password was given', r;
        END IF;
        EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L', r, pw);
    END IF;

    -- (b) read access
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), r);
    EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', r);
    EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA public TO %I', r);
    EXECUTE format('GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO %I', r);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO %I', r);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON SEQUENCES TO %I', r);

    -- (c) nothing else
    EXECUTE format('REVOKE %s ON ALL TABLES IN SCHEMA public FROM %I', table_writes, r);
    EXECUTE format('REVOKE USAGE, UPDATE ON ALL SEQUENCES IN SCHEMA public FROM %I', r);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE %s ON TABLES FROM %I', table_writes, r);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE USAGE, UPDATE ON SEQUENCES FROM %I', r);
    EXECUTE format('REVOKE CREATE ON SCHEMA public FROM %I', r);
    EXECUTE format('REVOKE CREATE ON DATABASE %I FROM %I', current_database(), r);
END
$dev_roles$;
