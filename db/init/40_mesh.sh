#!/bin/bash
# Shared investigation board and learning state. Safe to run again: scripts/migrate.sh uses
# it to upgrade a database created before this file existed.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v mesh_pw="$MESH_DB_PASSWORD" <<'SQL'
SELECT 'CREATE ROLE mesh_service LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE'
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mesh_service') \gexec
ALTER ROLE mesh_service PASSWORD :'mesh_pw';
SELECT format('GRANT CONNECT ON DATABASE %I TO mesh_service', current_database()) \gexec
-- pgvector's type and operators live in schema public (use only; nobody may create there)
GRANT USAGE ON SCHEMA public TO orgmind_owner, dept_agents;

SET ROLE orgmind_owner;

-- ------------------------------------------------------------ hypothesis board
CREATE SCHEMA IF NOT EXISTS board;

CREATE TABLE IF NOT EXISTS board.investigations (
    investigation_id text PRIMARY KEY,
    space            text NOT NULL,              -- "live", or one evaluation run
    created_at       timestamptz NOT NULL DEFAULT now(),
    status           text NOT NULL,
    incident         jsonb NOT NULL,
    outcome          jsonb
);
-- Only typed claims fit here: there is no free-text column for a private fact to hide in.
CREATE TABLE IF NOT EXISTS board.claims (
    claim_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    investigation_id text NOT NULL REFERENCES board.investigations,
    source           text NOT NULL CHECK (source ~ '^[a-z][a-z0-9_-]{0,30}$'),
    metric           text NOT NULL CHECK (metric ~ '^[a-z_]{1,40}$'),
    node             text NOT NULL CHECK (node ~ '^[a-z]+\.[a-z_]+$'),
    segment          text NOT NULL CHECK (segment ~ '^(all|[a-z_]+=[A-Za-z0-9 _-]{1,24})$'),
    direction        text NOT NULL CHECK (direction IN ('up', 'down')),
    change_pct       double precision,
    confidence       double precision NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    evidence_id      text NOT NULL CHECK (evidence_id ~ '^[a-z][a-z0-9_-]*-ev-[0-9]{1,18}$')
);
-- Every step, for the live view and the replay slider.
CREATE TABLE IF NOT EXISTS board.timeline (
    step_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    investigation_id text NOT NULL REFERENCES board.investigations,
    ts               timestamptz NOT NULL DEFAULT now(),
    kind             text NOT NULL,
    actor            text NOT NULL,
    payload          jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS timeline_inv ON board.timeline (investigation_id, step_id);

-- ------------------------------------------------------------ learning state
CREATE SCHEMA IF NOT EXISTS learning;

-- Private memory: each department sees only its own past cases.
CREATE TABLE IF NOT EXISTS learning.memories (
    memory_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    space            text NOT NULL,
    dept             text NOT NULL REFERENCES meta.departments,
    investigation_id text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    signature        vector(38) NOT NULL,        -- which causal-map nodes moved, and which way
    cause            text NOT NULL,
    helpful          boolean NOT NULL
);
CREATE TABLE IF NOT EXISTS learning.trust (
    space text NOT NULL, topic text NOT NULL, peer text NOT NULL,
    alpha double precision NOT NULL, beta double precision NOT NULL,
    PRIMARY KEY (space, topic, peer)
);
CREATE TABLE IF NOT EXISTS learning.playbook (
    space text NOT NULL, topic text NOT NULL, cause text NOT NULL,
    wins int NOT NULL DEFAULT 0, losses int NOT NULL DEFAULT 0, weight double precision NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'promoted', 'retired')),
    source_investigations text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (space, topic, cause)
);
-- A full copy of trust and playbook before every update, so a bad one can be undone.
CREATE TABLE IF NOT EXISTS learning.versions (
    version bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    space text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
    reason text NOT NULL, snapshot jsonb NOT NULL
);

DO $$
DECLARE t record;
BEGIN
    FOR t IN SELECT n.nspname AS s, c.relname AS r FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE c.relkind = 'r' AND n.nspname IN ('board', 'learning') LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', t.s, t.r);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', t.s, t.r);
        EXECUTE format('DROP POLICY IF EXISTS mesh_all ON %I.%I', t.s, t.r);
        EXECUTE format('DROP POLICY IF EXISTS viewer_read ON %I.%I', t.s, t.r);
        IF t.r <> 'memories' THEN
            EXECUTE format('CREATE POLICY mesh_all ON %I.%I FOR ALL TO mesh_service USING (true) WITH CHECK (true)', t.s, t.r);
            EXECUTE format('CREATE POLICY viewer_read ON %I.%I FOR SELECT TO dashboard, evaluator USING (true)', t.s, t.r);
        END IF;
    END LOOP;
END $$;
DROP POLICY IF EXISTS own_dept_only ON learning.memories;
CREATE POLICY own_dept_only ON learning.memories FOR ALL TO dept_agents
    USING (dept = evidence.my_dept()) WITH CHECK (dept = evidence.my_dept());

DROP POLICY IF EXISTS mesh_insert ON eventlog.events;
CREATE POLICY mesh_insert ON eventlog.events FOR INSERT TO mesh_service WITH CHECK (true);

GRANT USAGE ON SCHEMA board, learning TO mesh_service, dashboard, evaluator;
GRANT USAGE ON SCHEMA learning TO dept_agents;
GRANT SELECT, INSERT, UPDATE ON board.investigations TO mesh_service;
GRANT SELECT, INSERT ON board.claims, board.timeline, learning.versions TO mesh_service;
GRANT SELECT, INSERT, UPDATE, DELETE ON learning.trust, learning.playbook TO mesh_service;
GRANT SELECT ON ALL TABLES IN SCHEMA board TO dashboard, evaluator;
GRANT SELECT ON learning.trust, learning.playbook, learning.versions TO dashboard, evaluator;
GRANT SELECT, INSERT ON learning.memories TO dept_agents;          -- the past cannot be rewritten
GRANT USAGE ON SCHEMA eventlog TO mesh_service;
GRANT INSERT ON eventlog.events TO mesh_service;
RESET ROLE;
SQL
