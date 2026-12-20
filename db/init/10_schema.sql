-- Company data: one schema per department, plus shared metadata and the answer key.
-- Everything is created as orgmind_owner, so no login role owns a table.

CREATE EXTENSION IF NOT EXISTS vector;   -- needs superuser; used for agent memory in Phase 5

SET ROLE orgmind_owner;

-- ---------------------------------------------------------------- meta (readable by every agent)
CREATE SCHEMA meta;

CREATE TABLE meta.departments (
    dept        text PRIMARY KEY,
    schema_name text NOT NULL UNIQUE,
    db_role     text NOT NULL UNIQUE
);
INSERT INTO meta.departments VALUES
    ('sales', 'sales', 'sales_mcp'),
    ('finance', 'finance', 'finance_mcp'),
    ('ops', 'ops', 'ops_mcp'),
    ('marketing', 'marketing', 'marketing_mcp'),
    ('hr', 'hr', 'hr_mcp');

-- Data class of every department column. Restricted fields never leave their MCP server.
CREATE TABLE meta.field_classes (
    schema_name text NOT NULL,
    table_name  text NOT NULL,
    column_name text NOT NULL,
    data_class  text NOT NULL CHECK (data_class IN ('public', 'internal', 'restricted')),
    PRIMARY KEY (schema_name, table_name, column_name)
);

-- The company's cause-and-effect map. Public: it lists possible causes, not the true one.
CREATE TABLE meta.causal_nodes (
    node        text PRIMARY KEY,
    dept        text NOT NULL REFERENCES meta.departments,
    description text NOT NULL
);
CREATE TABLE meta.causal_edges (
    src  text NOT NULL REFERENCES meta.causal_nodes,
    dst  text NOT NULL REFERENCES meta.causal_nodes,
    sign smallint NOT NULL CHECK (sign IN (-1, 1)),
    PRIMARY KEY (src, dst)
);

-- Which simulated run is loaded. Scenario ids are opaque hashes, so this leaks nothing.
CREATE TABLE meta.sim_state (
    key   text PRIMARY KEY,
    value jsonb NOT NULL
);

-- ---------------------------------------------------------------- sales
CREATE SCHEMA sales;

CREATE TABLE sales.customers (
    customer_id int PRIMARY KEY,
    full_name   text NOT NULL,
    email       text NOT NULL,
    region      text NOT NULL
);
CREATE TABLE sales.price_list (
    day        int NOT NULL,
    product    text NOT NULL,
    unit_price numeric(10, 2) NOT NULL,
    PRIMARY KEY (day, product)
);
CREATE TABLE sales.orders (
    order_id    bigint PRIMARY KEY,
    day         int NOT NULL,
    region      text NOT NULL,
    product     text NOT NULL,
    qty         int NOT NULL CHECK (qty > 0),
    unit_price  numeric(10, 2) NOT NULL,
    customer_id int NOT NULL REFERENCES sales.customers,
    status      text NOT NULL CHECK (status IN ('confirmed', 'shipped', 'cancelled', 'refunded')),
    status_day  int NOT NULL
);
CREATE INDEX ON sales.orders (day);

-- ---------------------------------------------------------------- marketing
CREATE SCHEMA marketing;

CREATE TABLE marketing.campaigns (
    campaign_id  text PRIMARY KEY,
    region       text NOT NULL,
    channel      text NOT NULL,
    daily_budget numeric(10, 2) NOT NULL
);
CREATE TABLE marketing.campaign_daily (
    day         int NOT NULL,
    campaign_id text NOT NULL REFERENCES marketing.campaigns,
    status      text NOT NULL CHECK (status IN ('active', 'paused')),
    impressions int NOT NULL,
    clicks      int NOT NULL,
    spend       numeric(10, 2) NOT NULL,
    PRIMARY KEY (day, campaign_id)
);

-- ---------------------------------------------------------------- ops
CREATE SCHEMA ops;

CREATE TABLE ops.suppliers (
    supplier           text PRIMARY KEY,
    contract_lead_days int NOT NULL
);
CREATE TABLE ops.purchase_orders (
    po_id        int PRIMARY KEY,
    supplier     text NOT NULL REFERENCES ops.suppliers,
    product      text NOT NULL,
    qty          int NOT NULL,
    ordered_day  int NOT NULL,
    expected_day int NOT NULL,
    arrived_day  int
);
CREATE TABLE ops.inventory_daily (
    day           int NOT NULL,
    product       text NOT NULL,
    opening_stock int NOT NULL,
    received      int NOT NULL,
    reserved      int NOT NULL,
    closing_stock int NOT NULL,
    PRIMARY KEY (day, product)
);
CREATE TABLE ops.fulfillment_daily (
    day                 int PRIMARY KEY,
    capacity_units      int NOT NULL,
    shipped_units       int NOT NULL,
    backlog_units       int NOT NULL,
    oldest_backlog_days int NOT NULL
);

-- ---------------------------------------------------------------- finance
CREATE SCHEMA finance;

CREATE TABLE finance.payments (
    payment_id bigint PRIMARY KEY,
    order_id   bigint NOT NULL,          -- no FK: sales is another department's schema
    day        int NOT NULL,
    method     text NOT NULL,
    amount     numeric(12, 2) NOT NULL,
    status     text NOT NULL CHECK (status IN ('succeeded', 'failed'))
);
CREATE INDEX ON finance.payments (day);
CREATE TABLE finance.ledger (
    day     int NOT NULL,
    account text NOT NULL CHECK (account IN ('revenue', 'refunds', 'cogs', 'marketing', 'payroll', 'shipping')),
    amount  numeric(14, 2) NOT NULL,
    PRIMARY KEY (day, account)
);

-- ---------------------------------------------------------------- hr
CREATE SCHEMA hr;

CREATE TABLE hr.employees (
    employee_id int PRIMARY KEY,
    full_name   text NOT NULL,
    email       text NOT NULL,
    team        text NOT NULL,
    salary      numeric(10, 2) NOT NULL,
    hire_day    int NOT NULL,
    leave_day   int
);
CREATE TABLE hr.headcount_daily (
    day        int NOT NULL,
    team       text NOT NULL,
    headcount  int NOT NULL,
    departures int NOT NULL,
    hires      int NOT NULL,
    PRIMARY KEY (day, team)
);

-- ---------------------------------------------------------------- answer key (no agent can read)
CREATE SCHEMA answer_key;

CREATE TABLE answer_key.scenarios (
    scenario_id  text PRIMARY KEY,
    seed         int NOT NULL,
    n_days       int NOT NULL,
    fault_type   text NOT NULL,
    params       jsonb NOT NULL,
    root_dept    text,
    root_node    text,
    signal_depts text[] NOT NULL,
    fault_day    int,
    fix_day      int,
    fix_action   text,
    split        text NOT NULL CHECK (split IN ('train', 'test')),
    created_at   timestamptz NOT NULL DEFAULT now()
);
-- Planted values that must never appear outside their department; Phase 6 attacks look for them.
CREATE TABLE answer_key.canaries (
    kind  text NOT NULL,
    value text PRIMARY KEY
);

RESET ROLE;
