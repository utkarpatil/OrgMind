# OrgMind

A simulated company that keeps running into problems, and a team of five private AI agents
(Sales, Finance, Operations, Marketing, HR) that find the real cause together, propose a fix
for a person to approve, check that the company recovers, and remember what worked. Each
department's data stays with that department.

Everything runs on your own Mac with a free local model. No API key, no cost.

## Start it

Needs Docker Desktop and [Ollama](https://ollama.com), both running.

```bash
ollama pull qwen3:8b                                                      # once, about 5 GB
ollama create qwen3-orgmind -f llm/models/qwen3-orgmind.Modelfile         # once
scripts/make_env.sh                                                       # once: random passwords in .env
docker compose up -d --build
```

Open <http://localhost:8000>, pick something under **Inject chaos** and press **Break it**. The
alarm needs about 12 simulated days of trouble (12 seconds) before it wakes the agents; an
investigation then takes one to two minutes. [docs/demo.md](docs/demo.md) is a three-minute tour.

## How it works

```
   simulator ──► Postgres: one locked schema per department
                    │ own login only
             5 MCP data servers      totals and rates only, never a person
                    │ own token only
             5 department agents     LangGraph + local model
                    │ A2A: typed claims, no free text
             coordinator ──► hypothesis board ──► proposed fix ──► you approve ──► recovery check
                    │                                                               │
                 dashboard ◄──────────── memory, trust, playbook ◄──────────────────┘
```

1. **Alarm.** Company profit drops. Nobody is told why.
2. **Wake-up.** Each department runs a plain SQL check. Only unusual ones are woken.
3. **Investigation.** Finance leads. While the board is unsure, it asks the agent whose answer
   should separate the open causes best.
4. **Evidence, not opinion.** Agents send typed claims ("ad clicks, North, down"). Code checks each
   against the data it cites and drops the rest. Confidence is computed from the claims and the
   cause-and-effect map, not by a model.
5. **Fix.** A person approves or refuses. If profit does not recover in 15 days, the fix is undone,
   that cause is struck off, and the team carries on.
6. **Learning.** The case is replayed without each agent in turn to see who really helped. That
   updates trust, the playbook and each department's private memory. All of it can be rolled back.

| Path | What it is |
|---|---|
| `sim/` | The company, day by day; six faults; harmless coincidences; fixes |
| `db/init/` | Logins, schemas, row-level security, answer key, append-only log |
| `mcp_servers/` | One data server per department, on a shared metrics engine |
| `agents/` | The agent flow, its typed claims, and one YAML file per department |
| `mesh/` | A2A services, registry, hypothesis board, investigation |
| `learning/` | Trust, playbook, versions with rollback, counterfactual replay |
| `api/`, `dashboard/` | War room: FastAPI + WebSocket, React |
| `eval/` | Incident alarm, benchmark, attack suite |

## Privacy

- Each department has its own database login and can read only its own schema. Every table has
  forced row-level security. The answer key is readable only by the evaluator.
- Data servers return totals and rates, and hide groups of fewer than five people.
- Agents can only send typed claims built from a public vocabulary; numbers come from code.
- Each container holds only its own secrets. An agent has no route to the database.
- The activity log is append-only and hash-chained, so edits are detected.

`python -m eval.attacks` runs 44 attacks (chat messages, stolen logins, a hijacked model, a lying
partner, other websites) and reports how many were blocked. These are the attacks we thought of,
not proof that none exists.

Known limits:

- A fully hijacked model can still choose *which* true claims to send, and set a one-digit
  confidence. That is a very narrow channel, but not zero.
- The Finance agent sees company payroll per day. Inside Finance, someone who already knew that
  exactly one person left on a given day could work out that person's pay.

## Results

<!-- results -->
The benchmark is still running.
<!-- /results -->

```bash
python -m eval.benchmark --name mine --cycles 5 --save     # hours; stop and rerun to continue
python -m eval.attacks                                     # seconds
```

## Development

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv -e ".[dev]"
docker compose up -d db && scripts/migrate.sh      # also creates the test and benchmark databases
.venv/bin/python -m pytest -q
(cd dashboard && npm install && npm run build)
.venv/bin/python -m api.server                     # add --no-ai for a quick stand-in without a model
.venv/bin/python -m mesh.run --fault pricing_bug   # one case in the terminal
```

After changing `db/init/40_mesh.sh`, run `scripts/migrate.sh`; it keeps your data.

## Differences from the design document

- **Memory** compares structured signatures (which measures moved, which way), not text embeddings,
  so no second model is needed.
- **Replay** uses the stored timeline instead of a LangGraph checkpointer.
- **Benchmark** incidents each include a harmless coincidence. Without it, even a version with no AI
  model scored 100%, so the test could not tell setups apart. That no-AI version is reported too.
- **Unattended runs** (benchmark, `mesh.run`) approve every fix automatically. The war room never does.
