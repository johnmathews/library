-- Give the runtime database roles a login and a password (docs/deployment.md §1.1.1).
--
-- Run by docker-compose.yml's `db-roles` one-shot, as the owner, before
-- `migrate`, on every `docker compose up`. Idempotent: it creates a role only
-- if missing and re-applies the passwords, so the environment stays their one
-- source and changing a password needs only the next `up`.
--
-- Migration 0045 creates the same roles without a login when they are missing
-- and owns their grants; it never touches LOGIN. Either may run first.
--
-- Needs psql 15 or newer (\getenv). The passwords come from the environment:
--   DB_APP_ROLE_PASSWORD     library_app
--   DB_SYSTEM_ROLE_PASSWORD  library_system

\set ON_ERROR_STOP on
\set QUIET on

\getenv app_password DB_APP_ROLE_PASSWORD
\getenv system_password DB_SYSTEM_ROLE_PASSWORD

-- Refuse an unset or empty password: psql would pass an unset variable
-- through as literal text, and Postgres reads an empty password as none.
\if :{?app_password}
\else
  \set app_password ''
\endif
\if :{?system_password}
\else
  \set system_password ''
\endif
SELECT :'app_password' = '' OR :'system_password' = '' AS missing_password \gset
\if :missing_password
  DO $$ BEGIN
    RAISE EXCEPTION 'DB_APP_ROLE_PASSWORD and DB_SYSTEM_ROLE_PASSWORD must both be set';
  END $$;
\endif

SELECT 'CREATE ROLE library_app NOSUPERUSER NOBYPASSRLS'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'library_app') \gexec
SELECT 'CREATE ROLE library_system NOSUPERUSER BYPASSRLS'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'library_system') \gexec

-- format(%L) quotes the password as a literal; \gexec runs the result without
-- echoing it.
SELECT format('ALTER ROLE library_app LOGIN PASSWORD %L', :'app_password') \gexec
SELECT format('ALTER ROLE library_system LOGIN PASSWORD %L', :'system_password') \gexec

\echo 'db-roles: library_app and library_system can log in'
