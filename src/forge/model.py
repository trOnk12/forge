"""
Core domain model for Forge.

Immutable event types representing the observable behavior of an AI agent.
See docs/RFC/0001-agent-event-model.md for the full specification.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4


class EventType(StrEnum):
    # Semantic layer (RFC-0001)
    OBSERVATION  = "observation"
    HYPOTHESIS   = "hypothesis"
    EVIDENCE     = "evidence"
    VERIFICATION = "verification"
    DECISION     = "decision"
    FEEDBACK     = "feedback"
    # Technical layer (RFC-0003)
    LLM_CALL     = "llm.call"
    TOOL_CALL    = "tool.call"
    ERROR        = "error"


Payload = dict[str, Any]
Tags    = dict[str, str]

SEMANTIC_TYPES  = frozenset({
    EventType.OBSERVATION, EventType.HYPOTHESIS, EventType.EVIDENCE,
    EventType.VERIFICATION, EventType.DECISION, EventType.FEEDBACK,
})
TECHNICAL_TYPES = frozenset({
    EventType.LLM_CALL, EventType.TOOL_CALL, EventType.ERROR,
})


@dataclass(frozen=True)
class Session:
    id:         UUID
    started_at: datetime
    label:      str | None           = None
    ended_at:   datetime | None      = None
    tags:       Tags                 = field(default_factory=dict)

    @staticmethod
    def create(label: str | None = None, tags: Tags | None = None) -> Session:
        return Session(
            id=uuid4(),
            started_at=datetime.now(timezone.utc),
            label=label,
            tags=tags or {},
        )

    def end(self) -> Session:
        return Session(
            id=self.id,
            started_at=self.started_at,
            label=self.label,
            ended_at=datetime.now(timezone.utc),
            tags=self.tags,
        )


@dataclass(frozen=True)
class Event:
    id:         UUID
    session_id: UUID
    type:       EventType
    timestamp:  datetime
    payload:    Payload
    parent_id:  UUID | None          = None
    tags:       Tags                 = field(default_factory=dict)

    @staticmethod
    def create(
        session_id: UUID,
        type:       EventType,
        payload:    Payload,
        parent_id:  UUID | None = None,
        tags:       Tags | None = None,
    ) -> Event:
        return Event(
            id=uuid4(),
            session_id=session_id,
            type=type,
            timestamp=datetime.now(timezone.utc),
            payload=payload,
            parent_id=parent_id,
            tags=tags or {},
        )
