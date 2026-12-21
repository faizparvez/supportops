-- Create the two database roles the app uses, in CI's throwaway Postgres only (spec 02, R42).
-- The passwords are not secrets: the service container exists for one CI job.
--
-- Run as the `postgres` superuser, connected to the test database:
--   psql -v ON_ERROR_STOP=1 -U postgres -d supportops_test < scripts/ci_create_roles.sql
--
-- Why not just use `postgres`: a superuser skips row-level security, so isolation tests that
-- connect as one would pass even with no policies at all.

-- Runs migrations and test fixtures. It owns the tables but, unlike Neon's owner role, can't
-- bypass RLS, so FORCE ROW LEVEL SECURITY applies to it.
CREATE ROLE supportops_owner LOGIN PASSWORD 'supportops_owner'
  NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;

-- What the running API connects as. Same attributes as on Neon (README, database setup).
CREATE ROLE supportops_app LOGIN PASSWORD 'supportops_app'
  NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;

-- The database owner may create tables in schema public (PostgreSQL 15+).
-- :"DBNAME" is psql's own variable for the connected database, quoted as an identifier.
ALTER DATABASE :"DBNAME" OWNER TO supportops_owner;

-- pgvector for the chunks table (spec 03, R1). Created here, as the superuser, because CI's
-- owner role isn't one; migration 0003's own CREATE EXTENSION IF NOT EXISTS is then a no-op.
-- On Neon the owner role can create it itself.
CREATE EXTENSION IF NOT EXISTS vector;
