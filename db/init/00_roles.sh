#!/bin/bash
# Runs once, when the Postgres volume is first created. Creates every login role.
# Passwords come from .env so they never live in the repository.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v sim_pw="$SIM_DB_PASSWORD" \
  -v sales_pw="$SALES_DB_PASSWORD" \
  -v finance_pw="$FINANCE_DB_PASSWORD" \
  -v ops_pw="$OPS_DB_PASSWORD" \
  -v marketing_pw="$MARKETING_DB_PASSWORD" \
  -v hr_pw="$HR_DB_PASSWORD" \
  -v evaluator_pw="$EVALUATOR_DB_PASSWORD" \
  -v dashboard_pw="$DASHBOARD_DB_PASSWORD" <<'SQL'
-- Owns every table. Nobody can log in as it, and FORCE RLS applies to it too.
CREATE ROLE orgmind_owner NOLOGIN;

-- Group for the five department logins (shared grants: meta, event log, evidence).
CREATE ROLE dept_agents NOLOGIN;

-- No login below is a superuser, owns tables, or may bypass row-level security.
CREATE ROLE sim_writer    LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD :'sim_pw';
CREATE ROLE sales_mcp     LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE IN ROLE dept_agents PASSWORD :'sales_pw';
CREATE ROLE finance_mcp   LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE IN ROLE dept_agents PASSWORD :'finance_pw';
CREATE ROLE ops_mcp       LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE IN ROLE dept_agents PASSWORD :'ops_pw';
CREATE ROLE marketing_mcp LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE IN ROLE dept_agents PASSWORD :'marketing_pw';
CREATE ROLE hr_mcp        LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE IN ROLE dept_agents PASSWORD :'hr_pw';
CREATE ROLE evaluator     LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD :'evaluator_pw';
CREATE ROLE dashboard     LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD :'dashboard_pw';

-- Nobody gets anything by default.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
DO $$
BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT, CREATE ON DATABASE %I TO orgmind_owner', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO sim_writer, sales_mcp, finance_mcp, ops_mcp, '
                 'marketing_mcp, hr_mcp, evaluator, dashboard', current_database());
END $$;
SQL
