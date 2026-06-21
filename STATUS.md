# Forge — Status

> This file is updated at the start and end of every working session.
> It is the single source of truth for where the project stands.
> If you want to know what was done, what is next, and what is unresolved — read this file.

---

## Current Phase

**Phase 5: Real Agent Integration**

The hypothesis is no longer theoretical. A real qwen2.5-coder:7b agent
runs against Ollama, emits Forge events with actual token counts and latency,
and the trace is inspectable via the CLI.

---

## What Exists Right Now

| Artifact                              | Status      | Notes                                        |
|---------------------------------------|-------------|----------------------------------------------|
| `MISSION.md`                          | ✅ Done     | The philosophical north star                 |
| `docs/RFC/0001-agent-event-model.md`  | ✅ Draft    | Core event model — 6 types, DAG, Session     |
| `pyproject.toml`                      | ✅ Skeleton | Dependencies declared, not yet justified     |
| `src/forge/model.py`                  | ✅ Done     | 9 event types (6 semantic + 3 technical)     |
| `src/forge/__init__.py`               | ✅ Done     | Public exports                               |
| `src/forge/store.py`                  | ✅ Done     | SQLiteEventStore + MemoryEventStore          |
| `src/forge/instrument.py`             | ✅ Done     | ForgeSession, timed — live instrumentation   |
| `src/forge/cli.py`                    | ✅ Done     | inspect, semantic, cost, diff commands       |
| `src/forge/query.py`                  | ✅ Done     | semantic_trace, cost_summary, diff           |
| `examples/real_agent.py`              | ✅ Done     | Real Ollama agent — qwen2.5-coder:7b         |
| `examples/real_agent.forge`           | ✅ Done     | Generated from real LLM calls (9 events)     |
| `examples/bug_fix.forge`             | ✅ Done     | Generated .forge file (17 events)            |
| `tests/test_forge.py`                 | ✅ Done     | 38 tests — 38 passing                        |
| `docs/RFC/0001-agent-event-model.md`  | ✅ Draft    | Semantic layer — 6 types, DAG, Session       |
| `docs/RFC/0002-storage-layer.md`      | ✅ Draft    | SQLite schema, interface, DAG traversal      |
| `docs/RFC/0003-technical-event-layer.md` | ✅ Draft | Technical layer — llm.call, tool.call, error |
| `docs/RFC/0004-query-api.md`          | ✅ Draft    | semantic filter, cost_summary, session diff  |
| `README.md`                           | ✅ Done     | North star document with worked example      |
| `.gitignore`                          | ✅ Done     | Excludes .forge files, .venv, caches         |

---

## Active Decisions

| Decision                              | Status      | RFC         |
|---------------------------------------|-------------|-------------|
| 6 semantic event types                | Accepted    | RFC-0001    |
| Causal DAG (single parent)            | Accepted    | RFC-0001    |
| Verification parent = Hypothesis      | Accepted    | RFC-0001    |
| Session as top-level container        | Accepted    | RFC-0001    |
| Agent as tag, not entity              | Accepted    | RFC-0001    |
| SQLite as default storage             | Accepted    | RFC-0002    |
| One .forge file per session           | Proposed    | RFC-0002    |
| Technical event layer (LLM calls)     | Deferred    | RFC-0003    |
| Error as event type                   | Open        | RFC-0001 Q5 |

---

## Open Questions (from RFC-0001)

- **Q1** — Single parent vs. multiple parents per event
- **Q2** — Where does LLM call behavior live?
- **Q3** — How is agent identity modeled in multi-agent systems?
- **Q4** — What is the unit of replay?
- **Q5** — How should errors be represented?

---

## Gaps Found During Model Validation

Running `examples/bug_fix_agent.py` revealed three gaps:

| # | Gap | Status |
|---|-----|--------|
| 1 | Verification with two evidence parents | **RESOLVED** — Verification parent = Hypothesis, not Evidence |
| 2 | No "action executed" event between Decision and Observation | **DEFERRED** — RFC-0003 (technical event layer) |
| 3 | Code reads folded into Evidence payload | **CLOSED** — Acceptable, Evidence bundles query + result |

---

## What Comes Next

Priority order:

1. **RFC-0005** — replay: use a saved session as a test fixture for agent regression testing
2. **`forge replay`** CLI command
3. **OpenAI/Anthropic instrumentation** — wrap real API clients so events emit automatically

## The Hypothesis — Current Status

Tested against a real LLM (qwen2.5-coder:7b via Ollama).
The six semantic event types captured the full reasoning without gaps.
The two LLM calls are separately trackable with real token counts.
No new event types were needed.

**Hypothesis still holds.**

---

## What We Are NOT Doing Yet

- No CLI
- No UI
- No SDK
- No cloud
- No LLM integration
- No benchmarks

---

## Session Log

| Date       | Session Summary                                                                               |
|------------|-----------------------------------------------------------------------------------------------|
| 2026-06-21 | Project born. RFC-0001 drafted. Mission defined. Moved to C:\Forge.                                                      |
| 2026-06-21 | Gap #1 resolved (Verification parent rule). RFC-0002 written + implemented. 23 tests passing. Phase 2 complete.          |
| 2026-06-21 | RFC-0003 written + implemented. Full two-layer example with .forge file. 23/23 tests.                                    |
| 2026-06-21 | README written. .gitignore added. Project is in a presentable state.                                                      |

---

## The Hypothesis We're Testing

> Event sourcing + causal DAG + six semantic types = the right primitive for autonomous agents.

We will know this is right when a real agent's behavior is fully explainable using only this model.
We will know this is wrong when we hit a case the model cannot express.

---

*Updated: 2026-06-21*
