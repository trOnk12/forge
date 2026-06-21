"""
Worked example: A bug-fixing agent — full two-layer trace.

Demonstrates both layers from RFC-0001 and RFC-0003:
  Semantic:  Observation, Hypothesis, Evidence, Verification, Decision, Feedback
  Technical: llm.call, tool.call, error

The trace is written to a real .forge file (SQLite).
Run ancestors() on the final Feedback to see the full causal chain.

Run
---
    cd C:\\Forge
    python examples/bug_fix_agent.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from forge.model import Event, EventType, Session
from forge.store import SQLiteEventStore


def build_trace(session: Session) -> list[Event]:
    sid = session.id
    events: list[Event] = []

    def emit(type: EventType, payload: dict, parent_id=None) -> Event:
        e = Event.create(session_id=sid, type=type, payload=payload,
                         parent_id=parent_id)
        events.append(e)
        return e

    # -----------------------------------------------------------------------
    # [0] User hands the agent a task
    # -----------------------------------------------------------------------
    obs_task = emit(EventType.OBSERVATION, {
        "source": "user",
        "content": (
            "CI failure: tests/test_payment.py::test_payment_gateway "
            "raises ConnectionError. Branch: main. Last green: 3 days ago."
        ),
    })

    # -----------------------------------------------------------------------
    # [1] LLM called to form an initial hypothesis
    # -----------------------------------------------------------------------
    llm_1 = emit(EventType.LLM_CALL, {
        "model": "gpt-4o",
        "provider": "openai",
        "prompt_tokens": 320,
        "completion_tokens": 95,
        "latency_ms": 1240,
        "temperature": 0.2,
    }, parent_id=obs_task.id)

    hyp = emit(EventType.HYPOTHESIS, {
        "claim": "The test makes a live HTTP request — requests.post() is not mocked.",
        "confidence": 0.75,
        "basis": "ConnectionError in a test implies a real network call was attempted.",
    }, parent_id=llm_1.id)

    # -----------------------------------------------------------------------
    # [2] Tool called to read the test file
    # -----------------------------------------------------------------------
    tool_read_test = emit(EventType.TOOL_CALL, {
        "tool": "read_file",
        "arguments": {"path": "tests/test_payment.py"},
        "result": (
            "def test_payment_gateway():\n"
            "    response = payment.charge(amount=100)\n"
            "    assert response.status == 'ok'\n"
        ),
        "latency_ms": 8,
        "success": True,
    }, parent_id=hyp.id)

    ev_1 = emit(EventType.EVIDENCE, {
        "query": "Does test_payment_gateway mock requests.post()?",
        "result": "No mock.patch found. payment.charge() calls requests.post() directly.",
        "supports": True,
    }, parent_id=hyp.id)

    # -----------------------------------------------------------------------
    # [3] Tool called to read conftest.py — returns an error on first attempt
    # -----------------------------------------------------------------------
    tool_read_conftest_fail = emit(EventType.TOOL_CALL, {
        "tool": "read_file",
        "arguments": {"path": "conftest.py"},
        "result": None,
        "latency_ms": 5,
        "success": False,
    }, parent_id=hyp.id)

    err = emit(EventType.ERROR, {
        "error_type": "FileNotFoundError",
        "message": "conftest.py not found at project root — trying tests/conftest.py",
        "recoverable": True,
    }, parent_id=tool_read_conftest_fail.id)

    # -----------------------------------------------------------------------
    # [4] Retry with correct path
    # -----------------------------------------------------------------------
    tool_read_conftest_ok = emit(EventType.TOOL_CALL, {
        "tool": "read_file",
        "arguments": {"path": "tests/conftest.py"},
        "result": "# conftest.py\nimport pytest\n\n@pytest.fixture\ndef db(): ...\n",
        "latency_ms": 6,
        "success": True,
    }, parent_id=err.id)

    ev_2 = emit(EventType.EVIDENCE, {
        "query": "Does tests/conftest.py define a global HTTP mock?",
        "result": "Only database fixtures. No HTTP mocking.",
        "supports": True,
    }, parent_id=hyp.id)

    # -----------------------------------------------------------------------
    # [5] LLM called to verify and conclude
    # -----------------------------------------------------------------------
    llm_2 = emit(EventType.LLM_CALL, {
        "model": "gpt-4o",
        "provider": "openai",
        "prompt_tokens": 680,
        "completion_tokens": 140,
        "latency_ms": 1850,
        "temperature": 0.2,
    }, parent_id=hyp.id)

    verification = emit(EventType.VERIFICATION, {
        "outcome": "confirmed",
        "conclusion": (
            "The test calls payment.charge() -> requests.post() with no mock. "
            "The test was always brittle — it passed only when staging was reachable."
        ),
    }, parent_id=hyp.id)  # Verification resolves the Hypothesis, not any specific Evidence

    # -----------------------------------------------------------------------
    # [6] LLM decides what to do
    # -----------------------------------------------------------------------
    llm_3 = emit(EventType.LLM_CALL, {
        "model": "gpt-4o",
        "provider": "openai",
        "prompt_tokens": 820,
        "completion_tokens": 210,
        "latency_ms": 2100,
        "temperature": 0.2,
    }, parent_id=verification.id)

    decision = emit(EventType.DECISION, {
        "action": "Add @mock.patch('payment.requests.post') to test_payment_gateway.",
        "rationale": (
            "Minimal targeted fix. Does not change production code. "
            "Avoids global fixture side-effects."
        ),
    }, parent_id=llm_3.id)

    # -----------------------------------------------------------------------
    # [7] Tool applies the fix
    # -----------------------------------------------------------------------
    tool_write = emit(EventType.TOOL_CALL, {
        "tool": "write_file",
        "arguments": {
            "path": "tests/test_payment.py",
            "patch": "@mock.patch('payment.requests.post') added",
        },
        "result": "File written.",
        "latency_ms": 11,
        "success": True,
    }, parent_id=decision.id)

    # -----------------------------------------------------------------------
    # [8] Tool runs the tests
    # -----------------------------------------------------------------------
    tool_run_tests = emit(EventType.TOOL_CALL, {
        "tool": "run_tests",
        "arguments": {"target": "tests/test_payment.py"},
        "result": "1 passed in 0.03s",
        "latency_ms": 3200,
        "success": True,
    }, parent_id=tool_write.id)

    obs_result = emit(EventType.OBSERVATION, {
        "source": "test_runner",
        "content": "test_payment_gateway PASSED (0.03s)",
    }, parent_id=tool_run_tests.id)

    feedback = emit(EventType.FEEDBACK, {
        "rating": "positive",
        "comment": "Test passes. No regressions. Fix is correct.",
        "source": "test_runner",
    }, parent_id=obs_result.id)

    return events


def print_trace(events: list[Event], store: SQLiteEventStore) -> None:
    semantic = {EventType.OBSERVATION, EventType.HYPOTHESIS, EventType.EVIDENCE,
                EventType.VERIFICATION, EventType.DECISION, EventType.FEEDBACK}

    print("\n--- Full trace (all layers) ---\n")
    for i, e in enumerate(events):
        parent_idx = next((j for j, p in enumerate(events) if p.id == e.parent_id), None)
        layer = "SEM" if e.type in semantic else "TEC"
        parent_str = f"<- #{parent_idx}" if parent_idx is not None else "(root)"
        print(f"  #{i:02d} [{layer}] {e.type:<14}  {parent_str}")

    print("\n--- Semantic trace only ---\n")
    for i, e in enumerate(events):
        if e.type in semantic:
            key = list(e.payload.keys())[0]
            val = str(e.payload[key])[:70]
            print(f"  {e.type:<14}  {key}: {val}")

    print("\n--- Causal chain to final Feedback (ancestors query) ---\n")
    final = events[-1]
    chain = store.ancestors(final.id)
    for e in chain:
        print(f"  {e.type:<14}  id={str(e.id)[:8]}...")

    print("\n--- Cost summary ---\n")
    llm_calls = [e for e in events if e.type == EventType.LLM_CALL]
    total_prompt = sum(e.payload["prompt_tokens"] for e in llm_calls)
    total_completion = sum(e.payload["completion_tokens"] for e in llm_calls)
    total_latency = sum(e.payload["latency_ms"] for e in llm_calls)
    errors = [e for e in events if e.type == EventType.ERROR]
    print(f"  LLM calls:         {len(llm_calls)}")
    print(f"  Prompt tokens:     {total_prompt}")
    print(f"  Completion tokens: {total_completion}")
    print(f"  LLM latency:       {total_latency}ms")
    print(f"  Errors:            {len(errors)} (all recoverable: "
          f"{all(e.payload['recoverable'] for e in errors)})")


def main() -> None:
    forge_path = Path(__file__).parent.parent / "examples" / "bug_fix.forge"

    with SQLiteEventStore(forge_path) as store:
        session = Session.create(label="Fix failing test: test_payment_gateway")
        store.write_session(session)

        events = build_trace(session)
        for e in events:
            store.write_event(e)

        session = session.end()
        store.close_session(session)

        print(f"\nSession: {session.label}")
        print(f"File:    {forge_path}")
        print(f"Events:  {len(events)}")

        print_trace(events, store)


if __name__ == "__main__":
    main()
