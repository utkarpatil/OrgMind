# Three-minute demo

Before you start: `docker compose up -d`, Ollama running, <http://localhost:8000> open. Run one
case beforehand so the Learning tab is not empty.

| Time | Do | Say |
|---|---|---|
| 0:00 | Press **Run** | "This is a company, one day per second. Five departments, five AI agents, and none can see another's data." |
| 0:15 | **Inject chaos**: *Break a price*, then **Break it** | "I just broke one price. The agents are not told." |
| 0:30 | Point at Profit falling | "The only alarm is that profit is down." |
| 0:40 | Agents light up | "A cheap check decides who wakes up. Finance leads and asks whoever can best settle the question." |
| 1:10 | Agent chat | "They only exchange typed facts. No names, no free text, no raw data." |
| 1:30 | Hypothesis board and causal map | "Confidence is computed from evidence. Open one to see what speaks for and against it." |
| 1:50 | **Approve** | "Nothing is changed without a person. If profit does not come back, it undoes itself." |
| 2:10 | Drag the case slider back | "Every step can be replayed." |
| 2:25 | **Learning** tab | "It works out who really helped by replaying the case without them." |
| 2:45 | **Privacy** tab | "44 attacks tried, 44 blocked, and an activity log that cannot be quietly edited." |

An investigation takes one to two minutes on an M1, so cut the wait when recording, or start the
server with `--no-ai` for an instant (and honestly labelled) stand-in.

Optional: a partner company joins live.

```bash
.venv/bin/python -m mesh.outside_agent --name "PayFast status" --public-host host.docker.internal
```

Add `http://host.docker.internal:8300` under **Add an outside agent**.
