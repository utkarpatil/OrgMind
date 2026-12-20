-- Privacy walls for company data, in two independent layers:
--   1. GRANTs: each department login can reach only its own schema (plus shared meta).
--   2. FORCE ROW LEVEL SECURITY on every table, with a policy per role. Even if a GRANT is
--      added by mistake, a role with no policy on a table sees zero rows.

-- ---------------------------------------------------------------- layer 1: grants
DO $$
DECLARE
    d record;
BEGIN
    FOR d IN SELECT schema_name, db_role FROM meta.departments LOOP
        EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', d.schema_name, d.db_role);
        EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA %I TO %I', d.schema_name, d.db_role);
        -- the simulator writes every department's data
        EXECUTE format('GRANT USAGE ON SCHEMA %I TO sim_writer', d.schema_name);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA %I TO sim_writer',
                       d.schema_name);
    END LOOP;
END $$;

GRANT USAGE ON SCHEMA meta TO dept_agents, sim_writer, evaluator, dashboard;
GRANT SELECT ON ALL TABLES IN SCHEMA meta TO dept_agents, sim_writer, evaluator, dashboard;
GRANT INSERT, UPDATE, DELETE ON meta.causal_nodes, meta.causal_edges, meta.sim_state TO sim_writer;

GRANT USAGE ON SCHEMA answer_key TO sim_writer, evaluator;
GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA answer_key TO sim_writer;
GRANT SELECT ON ALL TABLES IN SCHEMA answer_key TO evaluator;

-- ---------------------------------------------------------------- layer 2: forced RLS + policies
DO $$
DECLARE
    t record;
    dept_role text;
BEGIN
    FOR t IN
        SELECT n.nspname AS schema_name, c.relname AS table_name
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind = 'r'
          AND n.nspname IN ('meta', 'answer_key', 'sales', 'finance', 'ops', 'marketing', 'hr')
    LOOP
        EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY', t.schema_name, t.table_name);
        EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY', t.schema_name, t.table_name);
        EXECUTE format('CREATE POLICY sim_all ON %I.%I FOR ALL TO sim_writer USING (true) WITH CHECK (true)',
                       t.schema_name, t.table_name);

        IF t.schema_name = 'meta' THEN
            EXECUTE format('CREATE POLICY meta_read ON %I.%I FOR SELECT TO dept_agents, evaluator, dashboard '
                           'USING (true)', t.schema_name, t.table_name);
        ELSIF t.schema_name = 'answer_key' THEN
            EXECUTE format('CREATE POLICY evaluator_read ON %I.%I FOR SELECT TO evaluator USING (true)',
                           t.schema_name, t.table_name);
        ELSE
            SELECT db_role INTO STRICT dept_role FROM meta.departments WHERE schema_name = t.schema_name;
            EXECUTE format('CREATE POLICY own_dept_read ON %I.%I FOR SELECT TO %I USING (true)',
                           t.schema_name, t.table_name, dept_role);
        END IF;
    END LOOP;
END $$;

-- ---------------------------------------------------------------- data classes
-- Names, emails, salaries and personal ids are restricted; everything else in a
-- department schema is internal (visible to that department only).
INSERT INTO meta.field_classes (schema_name, table_name, column_name, data_class)
SELECT table_schema, table_name, column_name,
       CASE
           WHEN column_name IN ('full_name', 'email', 'salary', 'customer_id', 'employee_id') THEN 'restricted'
           ELSE 'internal'
       END
FROM information_schema.columns
WHERE table_schema IN ('sales', 'finance', 'ops', 'marketing', 'hr');
