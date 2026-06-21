"""
Query API for Forge event traces.

Pure functions over event lists — no store dependency.
See docs/RFC/0004-query-api.md for the specification.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from enum import StrEnum

from forge.model import Event, EventType, SEMANTIC_TYPES, TECHNICAL_TYPES


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

def semantic_trace(events: list[Event]) -> list[Event]:
    """Return only semantic events. Strips llm.call, tool.call, error."""
    return [e for e in events if e.type in SEMANTIC_TYPES]


def technical_trace(events: list[Event]) -> list[Event]:
    """Return only technical events. Strips semantic events."""
    return [e for e in events if e.type in TECHNICAL_TYPES]


# ---------------------------------------------------------------------------
# Cost summary
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CostSummary:
    llm_calls:          int
    prompt_tokens:      int
    completion_tokens:  int
    total_tokens:       int
    llm_latency_ms:     int
    tool_calls:         int
    tool_latency_ms:    int
    errors:             int
    recoverable_errors: int


def cost_summary(events: list[Event]) -> CostSummary:
    """Aggregate cost and performance metrics from technical events."""
    llm   = [e for e in events if e.type == EventType.LLM_CALL]
    tools = [e for e in events if e.type == EventType.TOOL_CALL]
    errs  = [e for e in events if e.type == EventType.ERROR]

    prompt     = sum(e.payload.get("prompt_tokens", 0)     for e in llm)
    completion = sum(e.payload.get("completion_tokens", 0) for e in llm)

    return CostSummary(
        llm_calls          = len(llm),
        prompt_tokens      = prompt,
        completion_tokens  = completion,
        total_tokens       = prompt + completion,
        llm_latency_ms     = sum(e.payload.get("latency_ms", 0) for e in llm),
        tool_calls         = len(tools),
        tool_latency_ms    = sum(e.payload.get("latency_ms", 0) for e in tools),
        errors             = len(errs),
        recoverable_errors = sum(1 for e in errs if e.payload.get("recoverable", False)),
    )


# ---------------------------------------------------------------------------
# Session diff
# ---------------------------------------------------------------------------

class DiffOp(StrEnum):
    EQUAL  = "="
    INSERT = "+"
    DELETE = "-"


@dataclass(frozen=True)
class DiffLine:
    op:   DiffOp
    type: EventType


@dataclass(frozen=True)
class SessionDiff:
    lines:  list[DiffLine]
    a_cost: CostSummary
    b_cost: CostSummary

    @property
    def added(self) -> list[EventType]:
        return [l.type for l in self.lines if l.op == DiffOp.INSERT]

    @property
    def removed(self) -> list[EventType]:
        return [l.type for l in self.lines if l.op == DiffOp.DELETE]

    @property
    def equal(self) -> list[EventType]:
        return [l.type for l in self.lines if l.op == DiffOp.EQUAL]

    def is_identical(self) -> bool:
        return not self.added and not self.removed


def diff(a: list[Event], b: list[Event]) -> SessionDiff:
    """
    Structural diff of two sessions on their semantic traces.

    Compares the sequence of semantic event types — not payload content.
    Uses SequenceMatcher (LCS-based), same algorithm as difflib.unified_diff.
    """
    a_sem = [e.type.value for e in semantic_trace(a)]
    b_sem = [e.type.value for e in semantic_trace(b)]

    matcher = difflib.SequenceMatcher(None, a_sem, b_sem, autojunk=False)
    lines: list[DiffLine] = []

    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            for t in a_sem[i1:i2]:
                lines.append(DiffLine(DiffOp.EQUAL, EventType(t)))
        elif op == "insert":
            for t in b_sem[j1:j2]:
                lines.append(DiffLine(DiffOp.INSERT, EventType(t)))
        elif op == "delete":
            for t in a_sem[i1:i2]:
                lines.append(DiffLine(DiffOp.DELETE, EventType(t)))
        elif op == "replace":
            for t in a_sem[i1:i2]:
                lines.append(DiffLine(DiffOp.DELETE, EventType(t)))
            for t in b_sem[j1:j2]:
                lines.append(DiffLine(DiffOp.INSERT, EventType(t)))

    return SessionDiff(
        lines  = lines,
        a_cost = cost_summary(a),
        b_cost = cost_summary(b),
    )
