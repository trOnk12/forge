# RFC-0001: Agent Event Model

| Field      | Value                        |
|------------|------------------------------|
| Status     | Draft                        |
| Created    | 2026-06-21                   |
| Author     | Forge Maintainers            |
| Replaces   | —                            |
| Superseded | —                            |

---

## Abstract

This RFC defines the foundational event model for Forge: the vocabulary of immutable events
that represent the observable behavior of an AI agent. It establishes the core entities
(Session, Event), their relationships (causal DAG), the primitive event types, and the
constraints that all future Forge components must honor.

This RFC does **not** define storage format, wire protocol, SDK API, or visualization.
Those are consequences of this model, not inputs to it.

---

## 1. Problem Statement

AI agents are opaque by default.

When an agent succeeds, we cannot explain why. When it fails, we cannot trace the failure
to its cause. When it behaves unexpectedly, we have no audit trail. We rely on print
statements, ad-hoc logging, and fragile introspection hooks — each framework inventing
its own incompatible approach.

The root cause is the absence of a **standard event model**.

Without a shared model:
- Debugging requires reading source code, not inspecting data
- Post-mortem analysis is framework-dependent
- Comparing agents across implementations is impossible
- Replay and reproducibility are engineering nightmares

This is the same problem that motivated Git for code history, and OpenTelemetry for
distributed service tracing. Forge is the answer for AI agents.

---

## 2. Motivation

### 2.1 The Observability Gap

Mature software systems emit structured telemetry: logs, metrics, traces. Tools like
OpenTelemetry provide a standard model for *service behavior*. But a service is
reactive — it receives a request, computes a response, done.

An AI agent is **autonomous and iterative**. It forms beliefs, makes decisions, revisits
assumptions, and acts over multiple steps. The service model does not capture this.
We need a model designed for *reasoning systems*, not *request handlers*.

### 2.2 The Standard That Doesn't Exist Yet

LangChain has callbacks. LlamaIndex has events. AutoGen has transcripts. CrewAI has
task logs. None of these are compatible. None of them model *causality*. None of them
are portable across frameworks.

Forge has an opportunity to define the event model before the ecosystem fragments
further — but only if the model is simple enough to be adopted, expressive enough to
be useful, and stable enough to be trusted.

### 2.3 Why Now

The window for standardization is early. Formats become standards not because they
are the best conceivable design, but because they are adopted before the ecosystem
locks in. The cost of waiting is fragmentation. The cost of rushing is a bad model
that cannot be fixed without breaking everyone.

RFC-0001 must be conservative, composable, and correct.

---

## 3. Domain Model

### 3.1 Core Entities

```
Session
  │
  └── Event (root)
        │
        ├── Event
        │     └── Event
        │
        └── Event
              ├── Event
              └── Event
```

**Session**

A Session is the top-level container for a bounded unit of agent work. It represents
one invocation, one task, one reasoning loop — whatever boundary makes sense for the
agent. A Session has no payload of its own; it is defined entirely by the events it
contains.

A Session is analogous to:
- A Git repository (contains a history)
- An OpenTelemetry trace (contains spans)

Properties:
- Has a unique ID
- Has a start timestamp
- Has an optional end timestamp (absent if in-progress or crashed)
- Has a human-readable label (optional, for display)
- Has optional metadata (free-form key-value tags)

**Event**

An Event is an immutable record of something that happened within a Session. Events
are the atoms of Forge. Once written, an Event cannot be modified or deleted.

Properties:
- Has a unique ID (UUID v4)
- Belongs to exactly one Session
- Has exactly one parent Event, except the root Event which has none
- Has a type (from the vocabulary defined in Section 4)
- Has a timestamp (ISO 8601, UTC)
- Has a payload (structure is type-specific; see Section 4)
- Has optional tags (free-form `dict[str, str]` for cross-cutting concerns)

**The Causal DAG**

Events within a Session form a directed acyclic graph via parent references.
An edge from Event A to Event B means: *B was caused by A*.

This is not a temporal ordering — it is a causal ordering. Two events may share a
parent (branching). An event may be caused by an observation that happened earlier
in wall-clock time but only became relevant now.

The root of the DAG is the first event in the session. It has no parent.

Example causal chain:
```
Observation("user asked about X")
  └── Hypothesis("X is caused by Y")
        ├── Evidence("found document confirming Y")
        │     └── Verification("Y is indeed the cause")
        │           └── Decision("respond with Y as the answer")
        └── Evidence("found contradicting data")
              └── Hypothesis("actually X is caused by Z")
```

### 3.2 What Is Not a First-Class Entity

**Agent** is not a first-class entity. An agent is context on an event, not a node
in the model. This mirrors how OpenTelemetry treats processes — they are attributes
on spans, not top-level entities. Multi-agent scenarios are handled via tags
(e.g., `agent.name`, `agent.role`), not by extending the core model.

**Time** is not the primary axis. The DAG is. Timestamps exist for debugging and
display, but causal order is the semantically meaningful structure. Queries against
Forge data should traverse the DAG, not sort by time.

**LLM calls** are not events in this model. They are implementation details. How an
agent generates a Hypothesis (via GPT-4, a rule engine, or a lookup table) is
irrelevant to the event model. This is an explicit scope exclusion for RFC-0001.
See Section 7 (Open Questions) for the discussion of a technical event layer.

---

## 4. Event Types

RFC-0001 defines six primitive event types. This is the **complete vocabulary** for
version 1. No other types are valid until a subsequent RFC introduces them.

The types model the *semantic intent* of agent behavior, not the technical mechanism.

---

### `observation`

**The agent perceived something from its environment.**

An observation is any external input the agent receives: the initial task, a tool
result, a file read, a user message, a search result. Observations are the boundary
between the world and the agent's reasoning.

Observations are always leaves-or-roots in the causal chain: they cause things but
are not *caused by* reasoning (though they may be caused by a prior Decision to
gather information).

Payload fields:
```
source:   str          — where the observation came from (e.g. "user", "tool:search")
content:  str | dict   — the observed data
```

Example:
```json
{
  "type": "observation",
  "payload": {
    "source": "user",
    "content": "Find all Python files that import 'requests' and have no test coverage."
  }
}
```

---

### `hypothesis`

**The agent formed a belief about the world.**

A hypothesis is the agent's interpretation, inference, or theory. It represents
internal reasoning: "I believe X because of Y." Hypotheses may be confirmed,
refuted, or abandoned — that outcome is captured by subsequent events, not by
modifying the hypothesis.

A hypothesis is never the final answer. It is always a candidate.

Payload fields:
```
claim:      str   — the belief being expressed
confidence: float — optional, [0.0, 1.0], agent's self-reported confidence
basis:      str   — optional, brief rationale
```

Example:
```json
{
  "type": "hypothesis",
  "payload": {
    "claim": "The coverage gap is caused by missing __init__.py in the test directory.",
    "confidence": 0.7,
    "basis": "Observed import errors in test runner output."
  }
}
```

---

### `evidence`

**The agent gathered data to evaluate a hypothesis.**

Evidence is intentional observation: the agent looked for something specific. It is
distinct from a passive Observation in that it carries the purpose of the lookup.
Evidence does not conclude anything — it is data in service of a Verification.

Payload fields:
```
query:    str        — what was sought
result:   str | dict — what was found
supports: bool | None — optional, whether this data supports the parent hypothesis
```

Example:
```json
{
  "type": "evidence",
  "payload": {
    "query": "Check for __init__.py in tests/unit/",
    "result": "File not found.",
    "supports": true
  }
}
```

---

### `verification`

**The agent evaluated a hypothesis against evidence and reached a conclusion.**

A verification is the agent's explicit judgment: is the hypothesis confirmed, refuted,
or inconclusive? It is the moment a belief transitions from candidate to conclusion.

Verifications are decision points in the DAG. They often have multiple Evidence
events as siblings under the same Hypothesis parent.

Payload fields:
```
outcome:    "confirmed" | "refuted" | "inconclusive"
conclusion: str   — a plain-language summary of the finding
```

Example:
```json
{
  "type": "verification",
  "payload": {
    "outcome": "confirmed",
    "conclusion": "Missing __init__.py confirmed as root cause of import failures."
  }
}
```

---

### `decision`

**The agent committed to a course of action.**

A decision is the agent choosing what to do next. It is always downstream of
Observations, Hypotheses, or Verifications. A decision does not describe *how*
the action will be performed — only *that* it was chosen and *why*.

Payload fields:
```
action:     str   — what the agent decided to do
rationale:  str   — why this action was chosen
```

Example:
```json
{
  "type": "decision",
  "payload": {
    "action": "Create tests/unit/__init__.py and re-run the coverage check.",
    "rationale": "Verified root cause. Fix is low-risk and directly addresses the gap."
  }
}
```

---

### `feedback`

**The agent or environment evaluated the outcome of a decision or action.**

Feedback closes the loop. It may come from a human, an automated test, a metric,
or the agent itself (self-reflection). Feedback always references a prior event
(typically a Decision or another Feedback) and characterizes the outcome.

Feedback is never retroactive correction. It is a new event that *follows* the
event being evaluated. The original event remains unchanged.

Payload fields:
```
rating:   "positive" | "negative" | "neutral"
comment:  str          — explanation
source:   str          — who or what provided the feedback (e.g. "human", "test_runner")
```

Example:
```json
{
  "type": "feedback",
  "payload": {
    "rating": "positive",
    "comment": "Coverage increased from 61% to 84% after the fix.",
    "source": "test_runner"
  }
}
```

---

### Summary Table

| Type           | Represents                          | Caused By                  | Causes                      |
|----------------|-------------------------------------|----------------------------|-----------------------------|
| `observation`  | Perceived external input            | Environment / prior action | Hypotheses, Decisions       |
| `hypothesis`   | Formed belief / inference           | Observation, Verification  | Evidence, Verification      |
| `evidence`     | Intentionally gathered data         | Hypothesis                 | Verification                |
| `verification` | Judgment on a hypothesis            | Evidence                   | Decision, new Hypothesis    |
| `decision`     | Committed course of action          | Verification, Observation  | Observation (of outcome)    |
| `feedback`     | Evaluation of outcome               | Decision, external source  | New Hypothesis, new Decision|

---

## 5. Storage Alternatives

RFC-0001 does not mandate a storage implementation. It defines what must be stored
and what invariants must be preserved. The following options are evaluated for
reference; a subsequent RFC will specify the default.

### 5.1 Append-only JSON Lines File

Each event is a single JSON object on its own line. Sessions are separate files
or delimited by a session header line.

**Pros:** Zero dependencies. Human-readable. Trivially portable. Grep-friendly.  
**Cons:** No indexing. Full-scan required for queries. No integrity guarantees.  
**Best for:** Prototyping, export format, streaming.

### 5.2 SQLite (recommended default)

Events stored in a single SQLite file. Payload stored as a JSON column.
One table for sessions, one for events.

**Pros:** Zero server dependency. Single file. SQL querying. Mature and stable.
Supported everywhere Python runs.  
**Cons:** JSON payload queries are verbose. Concurrent writes require care.
Not ideal for analytics at scale.  
**Best for:** Local development, single-user debugging, the default Forge backend.

**Proposed schema sketch (non-normative):**
```
sessions(id, label, started_at, ended_at, tags_json)
events(id, session_id, parent_id, type, timestamp, payload_json, tags_json)
```

### 5.3 DuckDB

Columnar storage with excellent analytical query performance. JSON support
through native functions.

**Pros:** Exceptional for queries over large event histories. Parquet export.
SQL-native JSON path expressions.  
**Cons:** Less mature as an embedded database. Heavier dependency. Overkill for
single-session debugging.  
**Best for:** Offline analytics, bulk analysis of many sessions.

### 5.4 Pluggable Backend (interface-first design)

Define a storage interface in the Forge core. Ship SQLite as the default.
Allow DuckDB, PostgreSQL, or custom backends as plugins.

**Pros:** Never locked in. Community can contribute backends.  
**Cons:** Interface design is hard to get right. Risk of premature abstraction.  

**Recommendation:** Do not design the plugin interface until at least two concrete
backends exist. Abstract when you have evidence of what varies; not before.

---

## 6. Future Extensibility

### 6.1 Adding New Event Types

New event types are introduced via RFC. They must:
- Not redefine or overlap an existing type's semantic
- Be expressible as a composition of existing types if possible
- Follow the same payload schema conventions

The six types in Section 4 are the stable core. They should not be changed
without a deprecation RFC.

### 6.2 Technical Event Layer (RFC-0002 candidate)

The current model is semantic — it captures *what the agent meant to do*.
A future RFC may define a parallel technical layer: `llm.request`, `llm.response`,
`tool.call`, `tool.result`, `error`. Technical events would be linked to semantic
events via the same DAG mechanism.

This two-layer model is intentionally deferred. Building the semantic layer first
keeps RFC-0001 focused and avoids conflating agent intent with implementation detail.

### 6.3 Multi-Agent Sessions

The current model supports a single agent per session. Multi-agent scenarios
(agent orchestrating sub-agents, agent networks) are not in scope.

The expected extension path: sub-sessions with a parent session reference, and
agent identity on the root event. This does not require changing the event schema.

### 6.4 Schema Versioning

Every event carries an implicit schema version defined by the RFC that introduced
its type. When the payload schema of an existing type changes, it is a breaking
change and requires a new RFC and a version increment.

A `schema_version` field may be added to the Session in a future RFC.

### 6.5 Content Addressing (optional future direction)

Event IDs are currently UUID v4. A future RFC may explore content-addressed IDs
(hash of payload + parent_id + timestamp), enabling integrity verification similar
to Git's object model. This is not required for correctness but would strengthen
the "immutable audit trail" property.

---

## 7. Open Questions

These are unresolved design decisions that require real-world usage data before
they can be answered. They are intentionally left open rather than prematurely
closed.

---

**Q1: Single parent vs. multiple parents**

This RFC specifies single-parent events. But some agent reasoning patterns produce
events with multiple causes — a Decision that is the result of two independent
Verifications. Should events support multiple parent IDs?

*Risk of single parent:* Forces artificial serialization of parallel reasoning.  
*Risk of multiple parents:* Increases query complexity. Most graph traversal
assumptions break. What does "causal chain" mean with multiple parents?

*Current position:* Single parent until a concrete use case demands otherwise.
The cost of upgrading is low (add `parent_ids: list[UUID]`); the cost of getting
it wrong is high.

---

**Q2: Where does LLM behavior live?**

An agent calls GPT-4o. The call takes 3 seconds and costs $0.02. The response
contains a hallucination. Where is this captured?

The current model has no place for it — and that is intentional for RFC-0001.
But a Hypothesis emitted after an LLM call has no link back to the call that
generated it. This is a significant observability gap.

*Options:*
(a) Add `llm.call` as a technical event type in RFC-0001 (scope creep risk)  
(b) Capture it via tags on the Hypothesis (`llm.model`, `llm.latency_ms`)  
(c) Define a technical event layer in RFC-0002 and link via parent ID  

*Current position:* Option (c). Tags are a stopgap. The two-layer model is
the right architecture but requires its own RFC.

---

**Q3: How is agent identity modeled in multi-agent systems?**

If three agents collaborate on a session, do their events coexist in the same
DAG? Are there three sessions linked by a parent reference? Is agent identity
a tag or a first-class field?

*Current position:* Unresolved. Will not be addressed until multi-agent
patterns are observed in real usage.

---

**Q4: What is the unit of replay?**

Replay — re-running an agent from a saved state — is a stated goal of Forge.
But replay of what, exactly? A single event? A sub-DAG? A full session?

The answer determines storage requirements, API design, and what "immutable"
actually needs to guarantee. This cannot be answered without building at least
one working replay implementation.

---

**Q5: How should errors be represented?**

Agent failures (exceptions, timeouts, unexpected outputs) do not map cleanly
to the six event types. A `feedback` with `rating: "negative"` is insufficient.
An error is not feedback — it is an unexpected termination of the reasoning chain.

*Options:*
(a) Add `error` as a seventh primitive event type in RFC-0001  
(b) Represent errors as a `feedback` event with a structured payload extension  
(c) Defer to the technical event layer (RFC-0002)  

*Current position:* Leaning toward (a) — errors are observable enough to be
first-class. But the payload schema for errors is non-trivial and requires
careful design. Deferred pending a concrete proposal.

---

## Appendix A: Non-Goals

The following are explicitly out of scope for RFC-0001:

- Storage implementation or schema DDL
- SDK or client library API
- Wire protocol or serialization format
- Visualization or query interface
- LLM-specific event types
- Real-time streaming
- Cloud or multi-user scenarios
- Performance or scaling requirements

---

## Appendix B: Glossary

| Term         | Definition                                                              |
|--------------|-------------------------------------------------------------------------|
| Session      | A bounded unit of agent work; the root container for events             |
| Event        | An immutable record of a meaningful moment in agent reasoning           |
| Causal DAG   | The directed acyclic graph of events connected via parent references    |
| Root Event   | The first event in a session; has no parent                             |
| Semantic     | Describing agent intent and reasoning, not implementation mechanism     |
| Technical    | Describing implementation detail (LLM calls, tool invocations, etc.)   |
| Payload      | The type-specific structured data of an event                           |
| Tags         | Free-form `string → string` metadata attached to any event or session  |

---

*This RFC is a living document. Substantive changes require a new RFC or a
formal amendment to this one. Cosmetic changes (typos, formatting) may be
made without a new RFC.*
