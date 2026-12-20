# OrgMind

A simulated company that keeps running into problems, and a team of five private
department agents (Sales, Finance, Operations, Marketing, HR) that work together to find
the real cause, fix it, and get better each time — while each department's data stays private.

Status: **Phase 1** — the company simulator and the locked-down database.

## Quick start

Needs Docker Desktop (running).

```bash
scripts/make_env.sh                       # creates .env with random database passwords
docker compose up -d db                   # Postgres + pgvector; first start runs db/init/*
docker compose build tools
docker compose run --rm tools python -m sim.run --list-faults
docker compose run --rm tools python -m sim.run --seed 7 --fault campaign_paused
docker compose run --rm tools pytest -q   # simulator + database security tests
```

The database is reachable from this Mac only, at `localhost:5432` (database `orgmind`).
If you change anything in `db/init/`, rebuild it from scratch with
`docker compose down -v && docker compose up -d db` — this deletes all data.

## What is in Phase 1

| Path | What it is |
|---|---|
| `sim/engine.py` | The company, simulated day by day: marketing → orders → payments → shipping → refunds → restocking → ledger |
| `sim/faults.py` | Six injectable faults, each with train/test variants and its own answer key |
| `sim/causal_map.py` | The cause-and-effect map agents may read (possible causes, not the true one) |
| `sim/run.py` | Command line: simulate, inject, print before/after KPIs, load into Postgres |
| `db/init/` | Roles, one schema per department, FORCE row-level security, answer-key schema, the two logs |
| `tests/` | Determinism, fault effects and recovery; privacy walls and log tamper checks |

### Faults

| Fault | Root cause (department) | Where it shows |
|---|---|---|
| `campaign_paused` | a search campaign paused in one region (marketing) | marketing, sales, finance |
| `pricing_bug` | one product sold far below price (sales) | sales, finance |
| `ad_fraud` | bots click a social campaign (marketing) | marketing, finance |
| `payment_failure` | gateway rejects one payment method (finance) | finance, sales |
| `supplier_delay` | a supplier delivers days late (ops) | ops, sales, finance |
| `staff_quit` | warehouse staff quit at once (hr) | hr, ops, finance, sales |

### Privacy walls in the database

* One login per department (`sales_mcp`, …). Each can read only its own schema plus the
  shared `meta` schema. No login is a superuser, owns a table, or can bypass row-level security.
* Every table has **FORCE ROW LEVEL SECURITY**, so a mistaken GRANT still shows zero rows.
* `answer_key` is readable only by the `evaluator` login.
* Every column is tagged `public`, `internal` or `restricted` in `meta.field_classes`.
* `eventlog.events` is append-only for everyone (even the superuser, short of disabling
  triggers); the database sets each event's actor, time and position, and chains each
  event to the previous one with SHA-256. `eventlog.verify_chain()` finds any edit.
* `evidence.items` is the restricted evidence store: each department sees only its own rows.

Design doc: see the OrgMind project guide (Dec 2026).
