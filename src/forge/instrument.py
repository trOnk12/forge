"""
Forge instrumentation context.

Thin ergonomic wrapper around EventStore for live agent instrumentation.
Does not hide logic — it only makes emitting events convenient.

Usage
-----
    from forge.instrument import ForgeSession

    with ForgeSession(store, label="my task") as fs:
        obs = fs.observe("Do X", source="user")
        llm = fs.llm_call(model="qwen2.5-coder:7b", ..., parent_id=obs.id)
        hyp = fs.hypothesize("X is caused by Y", ..., parent_id=llm.id)
"""

from __future__ import annotations

import time
from typing import Any

from uuid import UUID

from forge.model import Event, EventType, Session
from forge.store import EventStore


class ForgeSession:
    """Live instrumentation context for one agent session."""

    def __init__(self, store: EventStore, label: str | None = None) -> None:
        self._store    = store
        self._session  = Session.create(label=label)
        self._last_id: UUID | None = None
        store.write_session(self._session)

    @property
    def last_id(self) -> UUID | None:
        """ID of the most recently emitted event — used as default parent."""
        return self._last_id

    @property
    def session(self) -> Session:
        return self._session

    # --- core ------------------------------------------------------------------

    def emit(
        self,
        type:      EventType,
        payload:   dict[str, Any],
        parent_id: Any = None,
    ) -> Event:
        e = Event.create(
            session_id=self._session.id,
            type=type,
            payload=payload,
            parent_id=parent_id,
        )
        self._store.write_event(e)
        self._last_id = e.id
        return e

    # --- semantic layer --------------------------------------------------------

    def observe(self, content: str, source: str = "user", parent_id: Any = None) -> Event:
        return self.emit(EventType.OBSERVATION,
                         {"source": source, "content": content}, parent_id)

    def hypothesize(self, claim: str, confidence: float,
                    basis: str, parent_id: Any = None) -> Event:
        return self.emit(EventType.HYPOTHESIS,
                         {"claim": claim, "confidence": confidence, "basis": basis},
                         parent_id)

    def evidence(self, query: str, result: str,
                 supports: bool, parent_id: Any = None) -> Event:
        return self.emit(EventType.EVIDENCE,
                         {"query": query, "result": result, "supports": supports},
                         parent_id)

    def verify(self, outcome: str, conclusion: str, parent_id: Any = None) -> Event:
        return self.emit(EventType.VERIFICATION,
                         {"outcome": outcome, "conclusion": conclusion}, parent_id)

    def decide(self, action: str, rationale: str, parent_id: Any = None) -> Event:
        return self.emit(EventType.DECISION,
                         {"action": action, "rationale": rationale}, parent_id)

    def feedback(self, rating: str, comment: str,
                 source: str = "agent", parent_id: Any = None) -> Event:
        return self.emit(EventType.FEEDBACK,
                         {"rating": rating, "comment": comment, "source": source},
                         parent_id)

    # --- technical layer -------------------------------------------------------

    def llm_call(
        self,
        model:             str,
        provider:          str,
        prompt_tokens:     int,
        completion_tokens: int,
        latency_ms:        int,
        parent_id:         Any = None,
    ) -> Event:
        return self.emit(EventType.LLM_CALL, {
            "model":             model,
            "provider":          provider,
            "prompt_tokens":     prompt_tokens,
            "completion_tokens": completion_tokens,
            "latency_ms":        latency_ms,
        }, parent_id)

    def tool_call(
        self,
        tool:       str,
        arguments:  dict[str, Any],
        result:     Any,
        latency_ms: int,
        success:    bool,
        parent_id:  Any = None,
    ) -> Event:
        return self.emit(EventType.TOOL_CALL, {
            "tool":       tool,
            "arguments":  arguments,
            "result":     result,
            "latency_ms": latency_ms,
            "success":    success,
        }, parent_id)

    def error(
        self,
        error_type:  str,
        message:     str,
        recoverable: bool,
        parent_id:   Any = None,
    ) -> Event:
        return self.emit(EventType.ERROR,
                         {"error_type": error_type, "message": message,
                          "recoverable": recoverable}, parent_id)

    # --- lifecycle -------------------------------------------------------------

    def close(self) -> Session:
        closed = self._session.end()
        self._store.close_session(closed)
        self._session = closed
        return closed

    def __enter__(self) -> ForgeSession:
        from forge.wrappers import set_active
        set_active(self)
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Timing helper — wraps a code block and returns elapsed ms
# ---------------------------------------------------------------------------

class timed:
    """Context manager that records wall-clock elapsed time in ms."""

    def __init__(self) -> None:
        self.ms: int = 0

    def __enter__(self) -> timed:
        self._start = time.perf_counter()
        return self

    def __exit__(self, *_: object) -> None:
        self.ms = int((time.perf_counter() - self._start) * 1000)
