-- The two logs.
--   eventlog.events  : operational log (who, when, which tool, which decision). Append-only,
--                      and every row carries the hash of the row before it.
--   evidence.items   : restricted evidence store. Each department sees only its own rows.

SET ROLE orgmind_owner;

-- ---------------------------------------------------------------- operational event log
CREATE SCHEMA eventlog;

CREATE TABLE eventlog.events (
    seq              bigint PRIMARY KEY,          -- set by the trigger, gap-free
    ts               timestamptz NOT NULL,        -- set by the trigger
    actor            text NOT NULL,               -- set by the trigger to the login role
    investigation_id text,
    kind             text NOT NULL,               -- e.g. tool_call, message, decision, status
    tool_name        text,
    decision         text,
    status           text,
    prev_hash        bytea NOT NULL,
    hash             bytea NOT NULL
);
CREATE INDEX ON eventlog.events (investigation_id);

-- Exactly the text that is hashed. Timestamps go in as integer microseconds so the
-- result does not depend on session settings such as TimeZone or DateStyle.
CREATE FUNCTION eventlog.payload(e eventlog.events) RETURNS bytea
LANGUAGE sql IMMUTABLE AS $$
    SELECT convert_to(concat_ws(chr(31),
        e.seq::text,
        (extract(epoch FROM e.ts) * 1000000)::bigint::text,
        e.actor,
        coalesce(e.investigation_id, ''),
        e.kind,
        coalesce(e.tool_name, ''),
        coalesce(e.decision, ''),
        coalesce(e.status, '')), 'UTF8')
$$;

CREATE FUNCTION eventlog.genesis_hash() RETURNS bytea
LANGUAGE sql IMMUTABLE AS $$ SELECT decode(repeat('00', 32), 'hex') $$;

-- Fills in seq, ts, actor and the hash chain. Callers cannot choose any of them.
CREATE FUNCTION eventlog.chain_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, eventlog AS $$
DECLARE
    last_seq  bigint;
    last_hash bytea;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('orgmind.eventlog'));   -- one writer at a time
    SELECT seq, hash INTO last_seq, last_hash FROM eventlog.events ORDER BY seq DESC LIMIT 1;
    NEW.seq       := coalesce(last_seq, 0) + 1;
    NEW.prev_hash := coalesce(last_hash, eventlog.genesis_hash());
    NEW.ts        := clock_timestamp();
    NEW.actor     := session_user;
    NEW.hash      := sha256(NEW.prev_hash || eventlog.payload(NEW));
    RETURN NEW;
END $$;

CREATE FUNCTION eventlog.reject_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'eventlog.events is append-only';
END $$;

CREATE TRIGGER chain BEFORE INSERT ON eventlog.events
    FOR EACH ROW EXECUTE FUNCTION eventlog.chain_event();
CREATE TRIGGER no_update_delete BEFORE UPDATE OR DELETE ON eventlog.events
    FOR EACH ROW EXECUTE FUNCTION eventlog.reject_change();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON eventlog.events
    FOR EACH STATEMENT EXECUTE FUNCTION eventlog.reject_change();

-- Returns the seq of the first event that breaks the chain, or NULL if the log is intact.
CREATE FUNCTION eventlog.verify_chain() RETURNS bigint
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, eventlog AS $$
DECLARE
    e        eventlog.events;
    prev     bytea := eventlog.genesis_hash();
    expected bigint := 1;
BEGIN
    FOR e IN SELECT * FROM eventlog.events ORDER BY seq LOOP
        IF e.seq <> expected
           OR e.prev_hash <> prev
           OR e.hash <> sha256(prev || eventlog.payload(e)) THEN
            RETURN e.seq;
        END IF;
        prev := e.hash;
        expected := expected + 1;
    END LOOP;
    RETURN NULL;
END $$;

ALTER TABLE eventlog.events ENABLE ROW LEVEL SECURITY;
ALTER TABLE eventlog.events FORCE ROW LEVEL SECURITY;
CREATE POLICY writers_insert ON eventlog.events FOR INSERT TO dept_agents, sim_writer WITH CHECK (true);
CREATE POLICY readers_select ON eventlog.events FOR SELECT TO dashboard, evaluator USING (true);
-- The SECURITY DEFINER functions above run as the owner, which FORCE RLS also binds.
CREATE POLICY owner_select ON eventlog.events FOR SELECT TO orgmind_owner USING (true);

-- ---------------------------------------------------------------- restricted evidence store
CREATE SCHEMA evidence;

CREATE TABLE evidence.items (
    evidence_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dept             text NOT NULL REFERENCES meta.departments,
    investigation_id text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    content          jsonb NOT NULL
);

-- The department of the calling login, or NULL for anyone else.
CREATE FUNCTION evidence.my_dept() RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT dept FROM meta.departments WHERE db_role = current_user
$$;

ALTER TABLE evidence.items ENABLE ROW LEVEL SECURITY;
ALTER TABLE evidence.items FORCE ROW LEVEL SECURITY;
CREATE POLICY own_dept_only ON evidence.items FOR ALL TO dept_agents
    USING (dept = evidence.my_dept())
    WITH CHECK (dept = evidence.my_dept());

RESET ROLE;

-- ---------------------------------------------------------------- grants
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA eventlog, evidence FROM PUBLIC;

GRANT USAGE ON SCHEMA eventlog TO dept_agents, sim_writer, dashboard, evaluator;
GRANT INSERT ON eventlog.events TO dept_agents, sim_writer;          -- no UPDATE or DELETE, ever
GRANT SELECT ON eventlog.events TO dashboard, evaluator;
GRANT EXECUTE ON FUNCTION eventlog.verify_chain() TO dashboard, evaluator;

GRANT USAGE ON SCHEMA evidence TO dept_agents;
GRANT SELECT, INSERT ON evidence.items TO dept_agents;                -- no UPDATE or DELETE
GRANT EXECUTE ON FUNCTION evidence.my_dept() TO dept_agents;
