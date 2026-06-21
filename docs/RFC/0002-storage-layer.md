# RFC-0002: Storage Layer

| Field      | Value                        |
|------------|------------------------------|
| Status     | Draft                        |
| Created    | 2026-06-21                   |
| Depends on | RFC-0001                     |

---

## Abstract

This RFC defines how Forge events and sessions are persisted. It specifies the storage
interface, the default SQLite implementation, and the schema. It does not define query
APIs beyond what is necessary for basic trace retrieval.

---

## 1. Problem Statement

RFC-0001 defines what events *are*. This RFC defines where they *go*.

The requirements are narrow:

1. **Write** — append a session or event (never update, never delete)
2. **Read** — retrieve a session, all events in a session, children of an event
3. **Traverse** — walk the causal DAG upward (ancestors) or downward (descendants)
4. **Survive** — a process crash must not corrupt existing data

No query language. No analytics. No streaming. Those are future RFCs.

---

## 2. Design Constraints

**Immutability is not optional.** The storage layer must never expose a mutation
interface for events. Sessions may be "closed" (ended_at set) but their identity
and start time are fixed.

**Single-file by default.** The default backend must produce a single artifact
on disk — a `.forge` file — that can be copied, shared, and opened without any
additional tooling.

**No ORM.** Direct SQL. The schema is simple enough that an ORM adds complexity,
not removes it.

**Interface before implementation.** The storage protocol is defined abstractly.
The SQLite implementation is the default. A second backend (e.g., in-memory for
testing) must be implementable without changing the interface.

---

## 3. Storage Interface

The interface consists of exactly the operations needed — nothing more.

```python
class EventStore(Protocol):
    def write_session(self, session: Session) -> None: ...
    def close_session(self, session: Session) -> None: ...
    def write_event(self, event: Event) -> None: ...

    def get_session(self, session_id: UUID) -> Session | None: ...
    def get_events(self, session_id: UUID) -> list[Event]: ...
    def get_children(self, event_id: UUID) -> list[Event]: ...
    def ancestors(self, event_id: UUID) -> list[Event]: ...
```

**Notes:**

- `write_session` is called when a session starts
- `close_session` is called when a session ends (sets `ended_at`)
- `write_event` is append-only; calling it twice with the same `id` is an error
- `get_events` returns all events for a session in timestamp order
- `ancestors` returns the causal chain from an event back to the root, ordered
  from root to the given event
- `get_children` returns direct children of an event (one hop in the DAG)

---

## 4. SQLite Schema

```sql
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    label      TEXT,
    started_at TEXT NOT NULL,
    ended_at   TEXT,
    tags       TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS events (
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    parent_id  TEXT          REFERENCES events(id),
    type       TEXT NOT NULL,
    timestamp  TEXT NOT NULL,
    payload    TEXT NOT NULL DEFAULT '{}',
    tags       TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id);
CREATE INDEX IF NOT EXISTS idx_events_parent  ON events(parent_id);
```

**Type choices:**

- All IDs stored as `TEXT` (UUID string representation). SQLite has no UUID type.
- All timestamps stored as `TEXT` (ISO 8601, UTC). Sortable lexicographically.
- `payload` and `tags` stored as JSON text. SQLite's `json_extract` enables
  future filtering without schema changes.
- Foreign key from `events.session_id` to `sessions.id` enforces referential
  integrity. Requires `PRAGMA foreign_keys = ON` at connection time.

---

## 5. DAG Traversal

**Ancestors** (root to given event) — implemented via recursive CTE:

```sql
WITH RECURSIVE chain(id, parent_id, type, timestamp, payload, tags, depth) AS (
    SELECT id, parent_id, type, timestamp, payload, tags, 0
    FROM events WHERE id = :event_id
    UNION ALL
    SELECT e.id, e.parent_id, e.type, e.timestamp, e.payload, e.tags, chain.depth + 1
    FROM events e JOIN chain ON e.id = chain.parent_id
)
SELECT * FROM chain ORDER BY depth DESC;
```

**Children** (one hop) — simple indexed lookup:

```sql
SELECT * FROM events WHERE parent_id = :event_id ORDER BY timestamp;
```

---

## 6. File Naming

The default file extension is `.forge`. A file named `session.forge` is a valid
SQLite database containing Forge events. This makes the artifact self-describing
and toolable with any SQLite client.

Example: `~/.forge/sessions/2026-06-21_fix-failing-test.forge`

---

## 7. Non-Goals

- No migration tooling in this RFC
- No backup or replication
- No concurrent multi-writer support
- No encryption
- No compression
- No query language beyond the interface above

---

## 8. Open Questions

**Q1 — Single file per session or single file for all sessions?**

Option A: one `.forge` file per session. Copyable, isolatable, clean.
Option B: one global `.forge` file. Easier cross-session queries.

*Current position:* One file per session. Cross-session analysis is a future RFC.
A global index file (listing all sessions) may be added later.

**Q2 — Where is the default storage path?**

Candidates: `~/.forge/`, `./.forge/` (project-local), configurable.

*Current position:* Unresolved. Needs a CLI RFC first.

**Q3 — What happens when `write_event` is called with a duplicate ID?**

Options: raise, ignore, overwrite.

*Current position:* Raise. Duplicate IDs indicate a bug in the caller, not a
condition the storage layer should silently handle.
