# RFC-0003: Technical Event Layer

| Field      | Value                        |
|------------|------------------------------|
| Status     | Draft                        |
| Created    | 2026-06-21                   |
| Depends on | RFC-0001, RFC-0002           |

---

## Abstract

RFC-0001 defined the *semantic* layer: what an agent *means* to do. This RFC defines
the *technical* layer: what actually happened at the implementation level. Three new
event types are introduced — `llm.call`, `tool.call`, and `error` — that slot into
the causal DAG between semantic events without changing the semantic model.

---

## 1. Problem Statement

The semantic layer answers: *what did the agent reason?*
The technical layer answers: *how did it do that, at what cost, and what broke?*

Without the technical layer:
- We cannot measure latency or token cost per reasoning step
- We cannot distinguish "agent decided not to act" from "tool call failed"
- We cannot tell whether a Hypothesis came from GPT-4o or a rule engine
- Errors are invisible — a session just ends without a root cause

The technical layer does not replace the semantic layer. It enriches it.

---

## 2. Design Principle: Interleaving, Not Wrapping

Technical events do not wrap semantic events. They are inserted **between** semantic
events in the causal DAG, as intermediate nodes.

```
Observation (semantic)
  └── llm.call (technical)        ← the LLM was called to process the observation
        └── Hypothesis (semantic) ← the LLM produced this belief
              └── tool.call (technical)  ← a tool was called to gather evidence
                    ├── Observation (semantic)  ← result of the tool call
                    └── error (technical)       ← or: the tool call failed
```

This means:
- Semantic events remain pure — they never contain technical metadata in their payload
- Technical events can be filtered out entirely to get a clean semantic trace
- Latency, cost, and errors are first-class observable facts, not annotations

---

## 3. New Event Types

### `llm.call`

**An LLM was invoked to produce a reasoning step.**

The `llm.call` event sits between the context that triggered the call and the
semantic event the LLM produced. Its parent is the event that caused the invocation.
Its child is the semantic event (Hypothesis, Decision, etc.) it produced.

Payload fields:
```
model:             str    — model identifier, e.g. "gpt-4o", "claude-3-5-sonnet"
provider:          str    — provider name, e.g. "openai", "anthropic"
prompt_tokens:     int    — tokens in the prompt
completion_tokens: int    — tokens in the completion
latency_ms:        int    — wall-clock time for the call
temperature:       float  — optional, sampling temperature used
```

Example:
```json
{
  "type": "llm.call",
  "payload": {
    "model": "gpt-4o",
    "provider": "openai",
    "prompt_tokens": 1250,
    "completion_tokens": 340,
    "latency_ms": 1823,
    "temperature": 0.7
  }
}
```

---

### `tool.call`

**A tool or function was invoked to interact with the environment.**

Tools are how agents act on the world: reading files, searching the web, calling
APIs, running code. A `tool.call` event captures the invocation and its result.
Its parent is the Decision (or Hypothesis) that triggered it. Its child is the
Observation of the result — or an `error` if the call failed.

Payload fields:
```
tool:        str          — tool name, e.g. "read_file", "web_search", "run_code"
arguments:   dict         — the arguments passed to the tool
result:      str | dict   — the return value (may be truncated for large results)
latency_ms:  int          — wall-clock time for the call
success:     bool         — whether the call completed without error
```

Example:
```json
{
  "type": "tool.call",
  "payload": {
    "tool": "read_file",
    "arguments": {"path": "tests/test_payment.py"},
    "result": "def test_payment_gateway():\n    ...",
    "latency_ms": 12,
    "success": true
  }
}
```

---

### `error`

**Something went wrong and the agent could not continue normally.**

An error is not negative feedback. It is an unexpected termination or failure of
a specific step. Its parent is the event that caused the failure. Errors may be
recoverable (the agent retries or takes an alternative path) or not.

A session that ends with an unrecovered error provides crucial debugging signal:
the `ancestors()` query from the error event gives the full failure path.

Payload fields:
```
error_type:   str   — Python exception class or category, e.g. "ConnectionError"
message:      str   — human-readable description
recoverable:  bool  — whether the agent attempted or could attempt recovery
```

Example:
```json
{
  "type": "error",
  "payload": {
    "error_type": "TimeoutError",
    "message": "Tool 'web_search' timed out after 30s",
    "recoverable": true
  }
}
```

---

## 4. Layer Separation

Consumers of Forge data can choose which layer to query:

**Semantic trace only** (human-readable reasoning):
```sql
SELECT * FROM events
WHERE session_id = ? AND type NOT IN ('llm.call', 'tool.call', 'error')
ORDER BY timestamp;
```

**Technical trace only** (cost + performance):
```sql
SELECT * FROM events
WHERE session_id = ? AND type IN ('llm.call', 'tool.call', 'error')
ORDER BY timestamp;
```

**Full trace** (complete causal chain):
```sql
SELECT * FROM events WHERE session_id = ? ORDER BY timestamp;
```

This separation is only possible because technical events are *not* merged into
semantic event payloads. The schema is unchanged — all events live in the same
table, distinguished by `type`.

---

## 5. Cost Accounting

The `llm.call` event enables per-session and per-step cost accounting:

```sql
SELECT
    SUM(json_extract(payload, '$.prompt_tokens'))     AS total_prompt_tokens,
    SUM(json_extract(payload, '$.completion_tokens')) AS total_completion_tokens,
    SUM(json_extract(payload, '$.latency_ms'))        AS total_latency_ms,
    COUNT(*)                                           AS total_llm_calls
FROM events
WHERE session_id = ? AND type = 'llm.call';
```

This is intentionally not a Forge API — it is a SQL query. The storage layer is
queryable. Forge does not need to wrap every possible analysis in a Python method.

---

## 6. Open Questions

**Q1 — Should `tool.call` carry both arguments AND result?**

Arguments are known at invocation time. Results are known at completion. For async
tools, these happen at different moments. A single event implies synchronous capture.

*Current position:* One event per completed call. Async tool tracing is out of scope.
If async tracing becomes necessary, `tool.call.start` / `tool.call.end` can be
introduced in a future RFC without breaking this one.

**Q2 — How should large tool results be handled?**

A tool that returns 50KB of file content will bloat the event store. Truncation
loses information. Storing by reference (path or hash) requires external storage.

*Current position:* Truncate at a configurable threshold (default: 2048 chars),
annotate with `truncated: true` in the payload. Content-addressed external storage
is RFC-0004 territory.

**Q3 — Should `error` have a `traceback` field?**

A Python traceback is high-signal for debugging but verbose and potentially
sensitive (file paths, internal module names).

*Current position:* Optional field `traceback: str | None`. Off by default.
The caller decides whether to include it.
