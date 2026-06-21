"""
Tests for the core event model (RFC-0001) and storage layer (RFC-0002).

These tests are the specification made executable.
If a test fails, the implementation violates the RFC.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from forge.model import Event, EventType, Session
from forge.store import SQLiteEventStore, MemoryEventStore
from forge.query import (
    semantic_trace, technical_trace, cost_summary,
    diff, DiffOp, CostSummary,
)


# ---------------------------------------------------------------------------
# Model tests (RFC-0001)
# ---------------------------------------------------------------------------

class TestSession:
    def test_create_assigns_id_and_timestamp(self):
        s = Session.create(label="test")
        assert s.id is not None
        assert s.started_at is not None
        assert s.label == "test"
        assert s.ended_at is None

    def test_session_is_immutable(self):
        s = Session.create()
        with pytest.raises(Exception):  # frozen=True raises FrozenInstanceError
            s.label = "changed"  # type: ignore[misc]

    def test_end_returns_new_session_with_ended_at(self):
        s = Session.create()
        closed = s.end()
        assert closed.ended_at is not None
        assert closed.id == s.id
        assert closed.started_at == s.started_at

    def test_end_does_not_mutate_original(self):
        s = Session.create()
        s.end()
        assert s.ended_at is None


class TestEvent:
    def test_create_assigns_id_and_timestamp(self):
        session_id = uuid4()
        e = Event.create(
            session_id=session_id,
            type=EventType.OBSERVATION,
            payload={"source": "user", "content": "hello"},
        )
        assert e.id is not None
        assert e.session_id == session_id
        assert e.type == EventType.OBSERVATION
        assert e.parent_id is None
        assert e.timestamp is not None

    def test_event_is_immutable(self):
        e = Event.create(
            session_id=uuid4(),
            type=EventType.DECISION,
            payload={"action": "do something"},
        )
        with pytest.raises(Exception):
            e.type = EventType.FEEDBACK  # type: ignore[misc]

    def test_parent_id_is_set(self):
        session_id = uuid4()
        parent = Event.create(session_id=session_id, type=EventType.OBSERVATION,
                              payload={"source": "user", "content": "x"})
        child = Event.create(session_id=session_id, type=EventType.HYPOTHESIS,
                             payload={"claim": "y"}, parent_id=parent.id)
        assert child.parent_id == parent.id

    def test_all_six_event_types_are_valid(self):
        session_id = uuid4()
        for event_type in EventType:
            e = Event.create(session_id=session_id, type=event_type, payload={})
            assert e.type == event_type

    def test_technical_event_types_have_namespaced_values(self):
        assert EventType.LLM_CALL.value  == "llm.call"
        assert EventType.TOOL_CALL.value == "tool.call"
        assert EventType.ERROR.value     == "error"

    def test_semantic_and_technical_sets_are_disjoint(self):
        from forge.model import SEMANTIC_TYPES, TECHNICAL_TYPES
        assert SEMANTIC_TYPES.isdisjoint(TECHNICAL_TYPES)

    def test_semantic_and_technical_sets_cover_all_types(self):
        from forge.model import SEMANTIC_TYPES, TECHNICAL_TYPES
        assert SEMANTIC_TYPES | TECHNICAL_TYPES == set(EventType)


# ---------------------------------------------------------------------------
# Storage tests (RFC-0002)
# ---------------------------------------------------------------------------

@pytest.fixture
def store(tmp_path: Path):
    with SQLiteEventStore(tmp_path / "test.forge") as s:
        yield s


class TestSQLiteEventStore:
    def test_write_and_read_session(self, store: SQLiteEventStore):
        session = Session.create(label="test session")
        store.write_session(session)
        retrieved = store.get_session(session.id)
        assert retrieved is not None
        assert retrieved.id == session.id
        assert retrieved.label == "test session"
        assert retrieved.ended_at is None

    def test_close_session_sets_ended_at(self, store: SQLiteEventStore):
        session = Session.create()
        store.write_session(session)
        closed = session.end()
        store.close_session(closed)
        retrieved = store.get_session(session.id)
        assert retrieved is not None
        assert retrieved.ended_at is not None

    def test_get_session_returns_none_for_unknown_id(self, store: SQLiteEventStore):
        assert store.get_session(uuid4()) is None

    def test_write_and_read_event(self, store: SQLiteEventStore):
        session = Session.create()
        store.write_session(session)
        event = Event.create(session_id=session.id, type=EventType.OBSERVATION,
                             payload={"source": "user", "content": "hello"})
        store.write_event(event)
        events = store.get_events(session.id)
        assert len(events) == 1
        assert events[0].id == event.id
        assert events[0].payload == {"source": "user", "content": "hello"}

    def test_duplicate_event_raises(self, store: SQLiteEventStore):
        session = Session.create()
        store.write_session(session)
        event = Event.create(session_id=session.id, type=EventType.OBSERVATION,
                             payload={})
        store.write_event(event)
        with pytest.raises(ValueError, match="Duplicate event id"):
            store.write_event(event)

    def test_get_children_returns_direct_children(self, store: SQLiteEventStore):
        session = Session.create()
        store.write_session(session)

        root = Event.create(session_id=session.id, type=EventType.OBSERVATION,
                            payload={"source": "user", "content": "task"})
        child_1 = Event.create(session_id=session.id, type=EventType.EVIDENCE,
                               payload={"query": "q1", "result": "r1"},
                               parent_id=root.id)
        child_2 = Event.create(session_id=session.id, type=EventType.EVIDENCE,
                               payload={"query": "q2", "result": "r2"},
                               parent_id=root.id)
        grandchild = Event.create(session_id=session.id, type=EventType.VERIFICATION,
                                  payload={"outcome": "confirmed", "conclusion": "c"},
                                  parent_id=child_1.id)

        for e in [root, child_1, child_2, grandchild]:
            store.write_event(e)

        children = store.get_children(root.id)
        child_ids = {c.id for c in children}
        assert child_ids == {child_1.id, child_2.id}
        assert grandchild.id not in child_ids

    def test_ancestors_returns_chain_from_root(self, store: SQLiteEventStore):
        session = Session.create()
        store.write_session(session)

        root = Event.create(session_id=session.id, type=EventType.OBSERVATION,
                            payload={"source": "user", "content": "task"})
        hypothesis = Event.create(session_id=session.id, type=EventType.HYPOTHESIS,
                                  payload={"claim": "x"}, parent_id=root.id)
        decision = Event.create(session_id=session.id, type=EventType.DECISION,
                                payload={"action": "do x"}, parent_id=hypothesis.id)

        for e in [root, hypothesis, decision]:
            store.write_event(e)

        chain = store.ancestors(decision.id)
        assert [e.id for e in chain] == [root.id, hypothesis.id, decision.id]

    def test_ancestors_of_root_is_just_root(self, store: SQLiteEventStore):
        session = Session.create()
        store.write_session(session)
        root = Event.create(session_id=session.id, type=EventType.OBSERVATION,
                            payload={"source": "user", "content": "x"})
        store.write_event(root)
        chain = store.ancestors(root.id)
        assert len(chain) == 1
        assert chain[0].id == root.id

    def test_payload_roundtrips_correctly(self, store: SQLiteEventStore):
        session = Session.create()
        store.write_session(session)
        payload = {
            "claim": "the bug is in module X",
            "confidence": 0.85,
            "nested": {"key": "value"},
        }
        event = Event.create(session_id=session.id, type=EventType.HYPOTHESIS,
                             payload=payload)
        store.write_event(event)
        retrieved = store.get_events(session.id)[0]
        assert retrieved.payload == payload

    def test_tags_roundtrip_correctly(self, store: SQLiteEventStore):
        session = Session.create(tags={"env": "test", "version": "0.1"})
        store.write_session(session)
        retrieved = store.get_session(session.id)
        assert retrieved is not None
        assert retrieved.tags == {"env": "test", "version": "0.1"}

    def test_technical_events_interleave_in_dag(self, store: SQLiteEventStore):
        """
        Validates the RFC-0003 interleaving pattern:
          Observation -> llm.call -> Hypothesis -> tool.call -> Observation
        Ancestors of final Observation must include the technical events.
        """
        from forge.model import SEMANTIC_TYPES, TECHNICAL_TYPES
        session = Session.create()
        store.write_session(session)

        obs_1 = Event.create(session_id=session.id, type=EventType.OBSERVATION,
                             payload={"source": "user", "content": "task"})
        llm = Event.create(session_id=session.id, type=EventType.LLM_CALL,
                           payload={"model": "gpt-4o", "provider": "openai",
                                    "prompt_tokens": 100, "completion_tokens": 50,
                                    "latency_ms": 900},
                           parent_id=obs_1.id)
        hyp = Event.create(session_id=session.id, type=EventType.HYPOTHESIS,
                           payload={"claim": "x"}, parent_id=llm.id)
        tool = Event.create(session_id=session.id, type=EventType.TOOL_CALL,
                            payload={"tool": "search", "arguments": {}, "result": "r",
                                     "latency_ms": 50, "success": True},
                            parent_id=hyp.id)
        obs_2 = Event.create(session_id=session.id, type=EventType.OBSERVATION,
                             payload={"source": "tool:search", "content": "r"},
                             parent_id=tool.id)

        for e in [obs_1, llm, hyp, tool, obs_2]:
            store.write_event(e)

        chain = store.ancestors(obs_2.id)
        chain_types = [e.type for e in chain]
        assert chain_types == [
            EventType.OBSERVATION,
            EventType.LLM_CALL,
            EventType.HYPOTHESIS,
            EventType.TOOL_CALL,
            EventType.OBSERVATION,
        ]

        semantic_in_chain = [e for e in chain if e.type in SEMANTIC_TYPES]
        technical_in_chain = [e for e in chain if e.type in TECHNICAL_TYPES]
        assert len(semantic_in_chain) == 3
        assert len(technical_in_chain) == 2

    def test_error_recovery_visible_in_dag(self, store: SQLiteEventStore):
        """
        A failed tool call followed by a successful retry creates a recoverable
        error branch. The retry's ancestors include the error, not a clean path.
        """
        session = Session.create()
        store.write_session(session)

        decision = Event.create(session_id=session.id, type=EventType.DECISION,
                                payload={"action": "read conftest"})
        tool_fail = Event.create(session_id=session.id, type=EventType.TOOL_CALL,
                                 payload={"tool": "read_file",
                                          "arguments": {"path": "conftest.py"},
                                          "result": None, "latency_ms": 5,
                                          "success": False},
                                 parent_id=decision.id)
        error = Event.create(session_id=session.id, type=EventType.ERROR,
                             payload={"error_type": "FileNotFoundError",
                                      "message": "not found", "recoverable": True},
                             parent_id=tool_fail.id)
        tool_retry = Event.create(session_id=session.id, type=EventType.TOOL_CALL,
                                  payload={"tool": "read_file",
                                           "arguments": {"path": "tests/conftest.py"},
                                           "result": "...", "latency_ms": 6,
                                           "success": True},
                                  parent_id=error.id)

        for e in [decision, tool_fail, error, tool_retry]:
            store.write_event(e)

        chain = store.ancestors(tool_retry.id)
        chain_types = [e.type for e in chain]
        # Chain is: decision -> tool.call(fail) -> error -> tool.call(retry)
        # error must appear between the two tool.call events
        error_idx = chain_types.index(EventType.ERROR)
        tool_call_indices = [i for i, t in enumerate(chain_types) if t == EventType.TOOL_CALL]
        assert len(tool_call_indices) == 2
        assert tool_call_indices[0] < error_idx < tool_call_indices[1]


# ---------------------------------------------------------------------------
# MemoryEventStore tests (RFC-0004) — validates the Protocol is real
# ---------------------------------------------------------------------------

def _make_linear_session(store, types: list[EventType]) -> tuple[Session, list[Event]]:
    """Helper: write a session with a linear chain of events."""
    session = Session.create()
    store.write_session(session)
    events = []
    parent_id = None
    for t in types:
        e = Event.create(session_id=session.id, type=t, payload={}, parent_id=parent_id)
        store.write_event(e)
        events.append(e)
        parent_id = e.id
    return session, events


class TestMemoryEventStore:
    def setup_method(self):
        self.store = MemoryEventStore()

    def test_write_and_read_session(self):
        s = Session.create(label="mem test")
        self.store.write_session(s)
        assert self.store.get_session(s.id) is not None
        assert self.store.get_session(s.id).label == "mem test"

    def test_duplicate_event_raises(self):
        s = Session.create()
        self.store.write_session(s)
        e = Event.create(session_id=s.id, type=EventType.OBSERVATION, payload={})
        self.store.write_event(e)
        with pytest.raises(ValueError, match="Duplicate event id"):
            self.store.write_event(e)

    def test_ancestors_matches_sqlite(self, tmp_path):
        types = [
            EventType.OBSERVATION, EventType.HYPOTHESIS,
            EventType.VERIFICATION, EventType.DECISION,
        ]
        mem = MemoryEventStore()
        sql = SQLiteEventStore(tmp_path / "cmp.forge")

        _, mem_events = _make_linear_session(mem, types)
        _, sql_events = _make_linear_session(sql, types)

        mem_chain = [e.type for e in mem.ancestors(mem_events[-1].id)]
        sql_chain = [e.type for e in sql.ancestors(sql_events[-1].id)]
        assert mem_chain == sql_chain == types

    def test_get_children_returns_only_direct_children(self):
        s, events = _make_linear_session(self.store, [
            EventType.OBSERVATION, EventType.HYPOTHESIS, EventType.DECISION,
        ])
        # add a sibling of hypothesis
        sibling = Event.create(
            session_id=s.id, type=EventType.EVIDENCE,
            payload={}, parent_id=events[0].id,
        )
        self.store.write_event(sibling)
        children = self.store.get_children(events[0].id)
        assert {c.id for c in children} == {events[1].id, sibling.id}


# ---------------------------------------------------------------------------
# Query API tests (RFC-0004)
# ---------------------------------------------------------------------------

def _make_events(types: list[EventType]) -> list[Event]:
    sid = uuid4()
    return [Event.create(session_id=sid, type=t, payload={}) for t in types]


class TestSemanticAndTechnicalFilters:
    def test_semantic_trace_excludes_technical(self):
        events = _make_events([
            EventType.OBSERVATION, EventType.LLM_CALL,
            EventType.HYPOTHESIS, EventType.TOOL_CALL,
            EventType.DECISION, EventType.ERROR,
        ])
        result = semantic_trace(events)
        assert all(e.type not in (EventType.LLM_CALL, EventType.TOOL_CALL, EventType.ERROR)
                   for e in result)
        assert len(result) == 3

    def test_technical_trace_excludes_semantic(self):
        events = _make_events([
            EventType.OBSERVATION, EventType.LLM_CALL,
            EventType.HYPOTHESIS, EventType.TOOL_CALL,
        ])
        result = technical_trace(events)
        assert all(e.type in (EventType.LLM_CALL, EventType.TOOL_CALL) for e in result)
        assert len(result) == 2

    def test_semantic_and_technical_are_complementary(self):
        events = _make_events(list(EventType))
        assert len(semantic_trace(events)) + len(technical_trace(events)) == len(events)


class TestCostSummary:
    def test_empty_events_returns_zero_summary(self):
        summary = cost_summary([])
        assert summary.llm_calls == 0
        assert summary.total_tokens == 0
        assert summary.errors == 0

    def test_counts_llm_calls(self):
        sid = uuid4()
        events = [
            Event.create(session_id=sid, type=EventType.LLM_CALL, payload={
                "model": "gpt-4o", "provider": "openai",
                "prompt_tokens": 100, "completion_tokens": 50, "latency_ms": 800,
            }),
            Event.create(session_id=sid, type=EventType.LLM_CALL, payload={
                "model": "gpt-4o", "provider": "openai",
                "prompt_tokens": 200, "completion_tokens": 75, "latency_ms": 1200,
            }),
        ]
        s = cost_summary(events)
        assert s.llm_calls == 2
        assert s.prompt_tokens == 300
        assert s.completion_tokens == 125
        assert s.total_tokens == 425
        assert s.llm_latency_ms == 2000

    def test_counts_recoverable_errors(self):
        sid = uuid4()
        events = [
            Event.create(session_id=sid, type=EventType.ERROR,
                         payload={"error_type": "A", "message": "m", "recoverable": True}),
            Event.create(session_id=sid, type=EventType.ERROR,
                         payload={"error_type": "B", "message": "m", "recoverable": False}),
        ]
        s = cost_summary(events)
        assert s.errors == 2
        assert s.recoverable_errors == 1


class TestSessionDiff:
    def test_identical_sessions_have_no_diff(self):
        types = [EventType.OBSERVATION, EventType.HYPOTHESIS, EventType.DECISION]
        a = _make_events(types)
        b = _make_events(types)
        result = diff(a, b)
        assert result.is_identical()
        assert result.added == []
        assert result.removed == []

    def test_extra_evidence_step_shows_as_insert(self):
        sid = uuid4()
        a = _make_events([
            EventType.OBSERVATION, EventType.HYPOTHESIS,
            EventType.VERIFICATION, EventType.DECISION,
        ])
        b = _make_events([
            EventType.OBSERVATION, EventType.HYPOTHESIS,
            EventType.EVIDENCE,               # extra step
            EventType.VERIFICATION, EventType.DECISION,
        ])
        result = diff(a, b)
        assert EventType.EVIDENCE in result.added
        assert result.removed == []

    def test_removed_step_shows_as_delete(self):
        a = _make_events([
            EventType.OBSERVATION, EventType.HYPOTHESIS,
            EventType.EVIDENCE, EventType.VERIFICATION, EventType.DECISION,
        ])
        b = _make_events([
            EventType.OBSERVATION, EventType.HYPOTHESIS,
            EventType.VERIFICATION, EventType.DECISION,  # evidence skipped
        ])
        result = diff(a, b)
        assert EventType.EVIDENCE in result.removed
        assert result.added == []

    def test_diff_ignores_technical_events(self):
        # sessions differ only in technical events — diff should show identical
        sid = uuid4()
        a = _make_events([EventType.OBSERVATION, EventType.LLM_CALL, EventType.DECISION])
        b = _make_events([EventType.OBSERVATION, EventType.DECISION])  # no llm.call
        result = diff(a, b)
        assert result.is_identical()

    def test_diff_carries_cost_summaries(self):
        sid = uuid4()
        a_events = [
            Event.create(session_id=sid, type=EventType.OBSERVATION, payload={}),
            Event.create(session_id=sid, type=EventType.LLM_CALL, payload={
                "prompt_tokens": 100, "completion_tokens": 50, "latency_ms": 900,
            }),
        ]
        b_events = [
            Event.create(session_id=sid, type=EventType.OBSERVATION, payload={}),
            Event.create(session_id=sid, type=EventType.LLM_CALL, payload={
                "prompt_tokens": 200, "completion_tokens": 100, "latency_ms": 1800,
            }),
        ]
        result = diff(a_events, b_events)
        assert result.a_cost.total_tokens == 150
        assert result.b_cost.total_tokens == 300
        assert result.b_cost.llm_latency_ms == 2 * result.a_cost.llm_latency_ms


