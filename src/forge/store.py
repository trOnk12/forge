"""
SQLite-backed event store for Forge.

See docs/RFC/0002-storage-layer.md for the full specification.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Protocol
from uuid import UUID

from forge.model import Event, EventType, Session


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------

def _session_to_row(s: Session) -> tuple:
    return (
        str(s.id),
        s.label,
        s.started_at.isoformat(),
        s.ended_at.isoformat() if s.ended_at else None,
        json.dumps(s.tags),
    )


def _event_to_row(e: Event) -> tuple:
    return (
        str(e.id),
        str(e.session_id),
        str(e.parent_id) if e.parent_id else None,
        e.type.value,
        e.timestamp.isoformat(),
        json.dumps(e.payload),
        json.dumps(e.tags),
    )


def _row_to_session(row: sqlite3.Row) -> Session:
    from datetime import datetime, timezone

    def _parse(ts: str | None) -> datetime | None:
        return datetime.fromisoformat(ts).replace(tzinfo=timezone.utc) if ts else None

    return Session(
        id=UUID(row["id"]),
        label=row["label"],
        started_at=datetime.fromisoformat(row["started_at"]).replace(tzinfo=timezone.utc),
        ended_at=_parse(row["ended_at"]),
        tags=json.loads(row["tags"]),
    )


def _row_to_event(row: sqlite3.Row) -> Event:
    from datetime import datetime, timezone

    return Event(
        id=UUID(row["id"]),
        session_id=UUID(row["session_id"]),
        parent_id=UUID(row["parent_id"]) if row["parent_id"] else None,
        type=EventType(row["type"]),
        timestamp=datetime.fromisoformat(row["timestamp"]).replace(tzinfo=timezone.utc),
        payload=json.loads(row["payload"]),
        tags=json.loads(row["tags"]),
    )


# ---------------------------------------------------------------------------
# Protocol (the interface all backends must satisfy)
# ---------------------------------------------------------------------------

class EventStore(Protocol):
    def write_session(self, session: Session) -> None: ...
    def close_session(self, session: Session) -> None: ...
    def write_event(self, event: Event) -> None: ...

    def get_session(self, session_id: UUID) -> Session | None: ...
    def get_events(self, session_id: UUID) -> list[Event]: ...
    def get_children(self, event_id: UUID) -> list[Event]: ...
    def ancestors(self, event_id: UUID) -> list[Event]: ...


# ---------------------------------------------------------------------------
# SQLite implementation
# ---------------------------------------------------------------------------

_SCHEMA = """
PRAGMA foreign_keys = ON;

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
"""

_ANCESTORS_CTE = """
WITH RECURSIVE chain(id, session_id, parent_id, type, timestamp, payload, tags, depth) AS (
    SELECT id, session_id, parent_id, type, timestamp, payload, tags, 0
    FROM events WHERE id = ?
    UNION ALL
    SELECT e.id, e.session_id, e.parent_id, e.type, e.timestamp, e.payload, e.tags,
           chain.depth + 1
    FROM events e JOIN chain ON e.id = chain.parent_id
)
SELECT id, session_id, parent_id, type, timestamp, payload, tags
FROM chain ORDER BY depth DESC;
"""


class SQLiteEventStore:
    """
    Append-only SQLite-backed implementation of EventStore.

    One instance = one .forge file = one session (by convention).
    The file is created on first use.
    """

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # --- writes ----------------------------------------------------------------

    def write_session(self, session: Session) -> None:
        self._conn.execute(
            "INSERT INTO sessions (id, label, started_at, ended_at, tags) "
            "VALUES (?, ?, ?, ?, ?)",
            _session_to_row(session),
        )
        self._conn.commit()

    def close_session(self, session: Session) -> None:
        if session.ended_at is None:
            raise ValueError("session.ended_at must be set before calling close_session")
        self._conn.execute(
            "UPDATE sessions SET ended_at = ? WHERE id = ?",
            (session.ended_at.isoformat(), str(session.id)),
        )
        self._conn.commit()

    def write_event(self, event: Event) -> None:
        try:
            self._conn.execute(
                "INSERT INTO events (id, session_id, parent_id, type, timestamp, payload, tags) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                _event_to_row(event),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Duplicate event id {event.id}") from exc

    # --- reads -----------------------------------------------------------------

    def get_session(self, session_id: UUID) -> Session | None:
        row = self._conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (str(session_id),)
        ).fetchone()
        return _row_to_session(row) if row else None

    def get_events(self, session_id: UUID) -> list[Event]:
        rows = self._conn.execute(
            "SELECT * FROM events WHERE session_id = ? ORDER BY timestamp",
            (str(session_id),),
        ).fetchall()
        return [_row_to_event(r) for r in rows]

    def get_children(self, event_id: UUID) -> list[Event]:
        rows = self._conn.execute(
            "SELECT * FROM events WHERE parent_id = ? ORDER BY timestamp",
            (str(event_id),),
        ).fetchall()
        return [_row_to_event(r) for r in rows]

    def ancestors(self, event_id: UUID) -> list[Event]:
        rows = self._conn.execute(_ANCESTORS_CTE, (str(event_id),)).fetchall()
        return [_row_to_event(r) for r in rows]

    # --- lifecycle -------------------------------------------------------------

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> SQLiteEventStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


# ---------------------------------------------------------------------------
# In-memory implementation (for testing and prototyping)
# ---------------------------------------------------------------------------

class MemoryEventStore:
    """
    In-memory implementation of EventStore. Zero disk I/O.

    Satisfies every invariant of SQLiteEventStore.
    Use in tests and prototyping; not suitable for persistence.
    """

    def __init__(self) -> None:
        self._sessions: dict[UUID, Session] = {}
        self._events:   dict[UUID, Event]   = {}

    # --- writes ----------------------------------------------------------------

    def write_session(self, session: Session) -> None:
        self._sessions[session.id] = session

    def close_session(self, session: Session) -> None:
        if session.ended_at is None:
            raise ValueError("session.ended_at must be set before calling close_session")
        self._sessions[session.id] = session

    def write_event(self, event: Event) -> None:
        if event.id in self._events:
            raise ValueError(f"Duplicate event id {event.id}")
        self._events[event.id] = event

    # --- reads -----------------------------------------------------------------

    def get_session(self, session_id: UUID) -> Session | None:
        return self._sessions.get(session_id)

    def get_events(self, session_id: UUID) -> list[Event]:
        return sorted(
            (e for e in self._events.values() if e.session_id == session_id),
            key=lambda e: e.timestamp,
        )

    def get_children(self, event_id: UUID) -> list[Event]:
        return sorted(
            (e for e in self._events.values() if e.parent_id == event_id),
            key=lambda e: e.timestamp,
        )

    def ancestors(self, event_id: UUID) -> list[Event]:
        chain: list[Event] = []
        current_id: UUID | None = event_id
        while current_id is not None:
            event = self._events.get(current_id)
            if event is None:
                break
            chain.append(event)
            current_id = event.parent_id
        chain.reverse()  # root first
        return chain
