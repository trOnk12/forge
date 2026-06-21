# RFC-0004: Query API

| Field      | Value                        |
|------------|------------------------------|
| Status     | Draft                        |
| Created    | 2026-06-21                   |
| Depends on | RFC-0001, RFC-0002, RFC-0003 |

---

## Abstract

This RFC defines the `forge.query` module: a set of pure functions over event
lists that answer the questions developers actually ask when debugging an agent.
It also introduces `MemoryEventStore` — an in-memory backend satisfying the
`EventStore` protocol, required for clean agent testing.

---

## 1. The Four Questions

Every debugging session for an AI agent reduces to four questions:

1. **What did it reason?** — the semantic trace, stripped of implementation noise
2. **What did it cost?** — tokens, latency, error rate
3. **How did this run differ from that run?** — structural diff of two sessions
4. **What caused this event?** — the causal chain (already in RFC-0002: `ancestors()`)

RFC-0004 answers questions 1, 2, and 3. Question 4 is already answered.

---

## 2. Query Functions

All query functions are **pure** — they take lists of `Event` objects and return
data. They do not touch the store. This makes them composable and testable
without a database.

```python
# forge/query.py

def semantic_trace(events: list[Event]) -> list[Event]
    """Filter to semantic events only. Strips llm.call, tool.call, error."""

def technical_trace(events: list[Event]) -> list[Event]
    """Filter to technical events only. Strips semantic events."""

def cost_summary(events: list[Event]) -> CostSummary
    """Aggregate cost and performance metrics from llm.call and tool.call events."""

def diff(a: list[Event], b: list[Event]) -> SessionDiff
    """Structural diff of two sessions. Operates on semantic traces only."""
```

---

## 3. CostSummary

```
CostSummary:
  llm_calls:         int   — number of LLM calls
  prompt_tokens:     int   — total prompt tokens
  completion_tokens: int   — total completion tokens
  total_tokens:      int   — prompt + completion
  llm_latency_ms:    int   — total LLM wall time
  tool_calls:        int   — number of tool calls
  tool_latency_ms:   int   — total tool wall time
  errors:            int   — number of error events
  recoverable_errors: int  — errors with recoverable: true
```

---

## 4. Session Diff

The diff operates on the **semantic trace** of two sessions. It produces a
line-by-line structural comparison — analogous to `git diff` on a file, but
the "file" is a sequence of reasoning steps.

```
  observation   =   (present in both)
  hypothesis    =
  evidence      =
+ evidence      +   (in B only — gathered more evidence)
  verification  =
  decision      =
  observation   =
+ error         +   (in B only — hit a recoverable error)
+ observation   +   (in B only — observed recovery result)
  feedback      =
```

`SessionDiff` also carries `CostSummary` for both sessions, making the cost
delta immediately visible.

The diff is intentionally structural — it compares the *shape* of reasoning,
not the content of payloads. Payload-level diff is out of scope for RFC-0004.

---

## 5. MemoryEventStore

A second implementation of the `EventStore` protocol backed by in-memory dicts.

Use cases:
- Testing agents without disk I/O
- Unit testing code that depends on `EventStore`
- Rapid prototyping

The `MemoryEventStore` must satisfy every invariant of `SQLiteEventStore`:
- Duplicate event IDs raise `ValueError`
- `ancestors()` returns the correct causal chain
- `get_children()` returns direct children only

The existence of two independent implementations validates that the `EventStore`
protocol is a real interface, not just documentation on `SQLiteEventStore`.

---

## 6. Non-Goals

- No full-text search on payload content
- No cross-session aggregation
- No time-series or streaming queries
- No payload-level diff (only structural / type-level)
