# Forge

> What is the missing abstraction for the age of autonomous AI agents?

We don't know the answer yet.

Our hypothesis: **a causally-ordered, immutable event log** — the same idea that
made Git right for code and OpenTelemetry right for services — is right for AI
agents.

Forge is the attempt to find out.

---

## What Forge Is

A local-first observability platform for AI agents.

When an agent runs, Forge records every meaningful thing it does — not as logs,
not as metrics, but as a **causal graph of typed, immutable events** stored in a
single SQLite file.

The result is a `.forge` file you can inspect, query, replay, and diff.

```
Session: "Fix failing test: test_payment_gateway"

  #00 [observation]   source: user       "CI failure: ConnectionError. Last green: 3 days ago."
  #01 [llm.call]      gpt-4o             1240ms  320+95 tokens
  #02 [hypothesis]    confidence: 0.75   "The test makes a live HTTP request — not mocked."
  #03 [tool.call]     read_file          tests/test_payment.py
  #04 [evidence]      supports: true     "No mock.patch found."
  #05 [tool.call]     read_file          conftest.py           [FAILED]
  #06 [error]         FileNotFoundError  recoverable: true
  #07 [tool.call]     read_file          tests/conftest.py     [retry]
  #08 [evidence]      supports: true     "No HTTP mocking in conftest."
  #09 [llm.call]      gpt-4o             1850ms
  #10 [verification]  outcome: confirmed
  #11 [llm.call]      gpt-4o             2100ms
  #12 [decision]      "Add @mock.patch('payment.requests.post')"
  #13 [tool.call]     write_file         fix applied
  #14 [tool.call]     run_tests          1 passed in 0.03s
  #15 [observation]   source: test_runner  "PASSED"
  #16 [feedback]      rating: positive
```

Notice the error on line 5. The agent recovered.
**The recovery is permanently visible in the causal chain.**
You cannot hide that it failed. That is not a limitation — that is the point.

---

## What Forge Is Not

- Not another LLM wrapper
- Not another agent framework
- Not an orchestration library
- Not a SaaS dashboard
- Not a startup

---

## The Event Model

Every agent action is one of nine immutable event types, split into two layers.

**Semantic layer** — what the agent *reasoned*:

| Type           | Meaning                                            |
|----------------|----------------------------------------------------|
| `observation`  | The agent perceived something from its environment |
| `hypothesis`   | The agent formed a belief about the world          |
| `evidence`     | The agent gathered data to evaluate a hypothesis   |
| `verification` | The agent judged a hypothesis against evidence     |
| `decision`     | The agent committed to a course of action          |
| `feedback`     | The agent or environment evaluated an outcome      |

**Technical layer** — what *actually happened* at the implementation level:

| Type        | Meaning                                              |
|-------------|------------------------------------------------------|
| `llm.call`  | An LLM was invoked (model, tokens, latency)          |
| `tool.call` | A tool or function was called (name, args, result)   |
| `error`     | Something went wrong (type, message, recoverable)    |

Events form a **directed acyclic graph** via parent references.
The edge means: *this event was caused by that one.*

---

## Getting Started

```bash
git clone https://github.com/your-org/forge
cd forge
pip install -e .
python examples/bug_fix_agent.py
```

This writes `examples/bug_fix.forge` — a SQLite file with a full 17-event agent
trace. Open it with any SQLite client.

---

## Instrumenting an Agent

```python
from forge import Session, Event, EventType, SQLiteEventStore
from pathlib import Path

with SQLiteEventStore(Path("my_agent.forge")) as store:
    session = Session.create(label="my task")
    store.write_session(session)

    obs = Event.create(
        session_id=session.id,
        type=EventType.OBSERVATION,
        payload={"source": "user", "content": "Summarise this document."},
    )
    store.write_event(obs)

    dec = Event.create(
        session_id=session.id,
        type=EventType.DECISION,
        payload={"action": "Call the summarisation tool."},
        parent_id=obs.id,
    )
    store.write_event(dec)

    store.close_session(session.end())
```

---

## Querying a Trace

```python
# All events in a session
events = store.get_events(session.id)

# Full causal chain leading to a specific event (root to event)
chain = store.ancestors(event.id)

# Semantic trace only — strip llm.call, tool.call, error
from forge import SEMANTIC_TYPES
reasoning = [e for e in events if e.type in SEMANTIC_TYPES]
```

Cost accounting — raw SQL on the `.forge` file:

```sql
SELECT
    COUNT(*)                                           AS llm_calls,
    SUM(json_extract(payload, '$.prompt_tokens'))     AS prompt_tokens,
    SUM(json_extract(payload, '$.completion_tokens')) AS completion_tokens,
    SUM(json_extract(payload, '$.latency_ms'))        AS total_latency_ms
FROM events
WHERE session_id = '<id>' AND type = 'llm.call';
```

---

## Design Principles

1. **Local first** — everything works offline, no cloud dependency
2. **Immutable events** — append-only, causally-ordered, never modified
3. **Two layers** — semantic (reasoning) and technical (implementation) are kept separate
4. **Explainability** — no magic scores; every action is directly inspectable
5. **Boring technology** — SQLite, Python dataclasses, recursive CTEs

---

## Project Structure

```
forge/
  src/forge/
    model.py          Event model: Session, Event, EventType (9 types)
    store.py          SQLiteEventStore: write, read, DAG traversal
  tests/
    test_forge.py     23 tests covering model invariants and storage
  examples/
    bug_fix_agent.py  Full two-layer trace of a real agent scenario
  docs/RFC/
    0001-agent-event-model.md      The semantic layer specification
    0002-storage-layer.md          SQLite schema and query interface
    0003-technical-event-layer.md  llm.call, tool.call, error
```

---

## The Hypothesis (falsifiable)

> The behavior of an autonomous AI agent can be fully explained by a
> causally-ordered, immutable sequence of six semantic event types —
> Observation, Hypothesis, Evidence, Verification, Decision, Feedback —
> enriched by three technical event types: llm.call, tool.call, error.

**Evidence that would prove this wrong:**
- An agent behavior that cannot be expressed in these nine types
- The model is too coarse to enable useful replay or diff
- Real-world adoption fails because the model doesn't match how agents actually work

If we are wrong, we will say so and find the better abstraction.

---

## Status

Early research. The model is specified and tested. The storage layer is
implemented. Nothing is stable yet.

See [STATUS.md](STATUS.md) for the current state of every component.

---

## License

MIT
