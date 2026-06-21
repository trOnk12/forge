"""
Forge Reasoning Analyzer — the core primitive that makes Forge not just a recorder.

Detects structural failures in agent reasoning by inspecting the causal event DAG.

Failures detected:
  - UNVERIFIED_HYPOTHESIS   : hypothesis with no verification child
  - HALLUCINATION_RISK      : high-confidence hypothesis with no evidence
  - DECISION_WITHOUT_VERIFY : decision not downstream of any verification
  - CONTRADICTED_HYPOTHESIS : evidence contradicts but verification says confirmed
  - REASONING_LOOP          : same hypothesis claim repeated 3+ times
  - TOKEN_WASTE             : many LLM calls, few semantic events produced
  - ORPHAN_EVIDENCE         : evidence event with no parent hypothesis
  - MISSING_OBSERVATION     : session has no root observation (blind reasoning)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID

from forge.model import Event, EventType, SEMANTIC_TYPES


# ---------------------------------------------------------------------------
# Finding types
# ---------------------------------------------------------------------------

class Severity(StrEnum):
    CRITICAL = "critical"
    WARNING  = "warning"
    INFO     = "info"


class FailureCode(StrEnum):
    UNVERIFIED_HYPOTHESIS    = "UNVERIFIED_HYPOTHESIS"
    HALLUCINATION_RISK       = "HALLUCINATION_RISK"
    DECISION_WITHOUT_VERIFY  = "DECISION_WITHOUT_VERIFY"
    CONTRADICTED_HYPOTHESIS  = "CONTRADICTED_HYPOTHESIS"
    REASONING_LOOP           = "REASONING_LOOP"
    TOKEN_WASTE              = "TOKEN_WASTE"
    ORPHAN_EVIDENCE          = "ORPHAN_EVIDENCE"
    MISSING_OBSERVATION      = "MISSING_OBSERVATION"


@dataclass(frozen=True)
class Finding:
    code:        FailureCode
    severity:    Severity
    title:       str
    detail:      str
    event_id:    UUID | None = None
    suggestion:  str         = ""


@dataclass(frozen=True)
class AnalysisResult:
    findings:       list[Finding]
    health_score:   int           # 0–100
    total_events:   int
    semantic_count: int
    technical_count: int
    total_tokens:   int
    total_latency:  int

    @property
    def critical(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.CRITICAL]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.WARNING]

    @property
    def passed(self) -> bool:
        return len(self.critical) == 0

    def grade(self) -> str:
        if self.health_score >= 90: return "A"
        if self.health_score >= 75: return "B"
        if self.health_score >= 55: return "C"
        if self.health_score >= 35: return "D"
        return "F"


# ---------------------------------------------------------------------------
# DAG helpers
# ---------------------------------------------------------------------------

def _build_dag(events: list[Event]) -> tuple[
    dict[UUID, Event],
    dict[UUID | None, list[Event]],
    dict[UUID, list[Event]],
]:
    by_id:    dict[UUID, Event]                  = {e.id: e for e in events}
    children: dict[UUID | None, list[Event]]     = {}
    parents:  dict[UUID, list[Event]]            = {}
    for e in events:
        children.setdefault(e.parent_id, []).append(e)
        parents.setdefault(e.id, [])
        if e.parent_id and e.parent_id in by_id:
            parents[e.id].append(by_id[e.parent_id])
    return by_id, children, parents


def _descendants(event_id: UUID, children: dict[UUID | None, list[Event]]) -> list[Event]:
    result = []
    stack  = list(children.get(event_id, []))
    while stack:
        e = stack.pop()
        result.append(e)
        stack.extend(children.get(e.id, []))
    return result


def _ancestors_ids(event_id: UUID, by_id: dict[UUID, Event]) -> set[UUID]:
    ids = set()
    cur = by_id.get(event_id)
    while cur and cur.parent_id:
        ids.add(cur.parent_id)
        cur = by_id.get(cur.parent_id)
    return ids


# ---------------------------------------------------------------------------
# Individual detectors
# ---------------------------------------------------------------------------

def _check_unverified_hypothesis(
    events: list[Event],
    by_id:  dict[UUID, Event],
    children: dict[UUID | None, list[Event]],
) -> list[Finding]:
    findings = []
    for e in events:
        if e.type != EventType.HYPOTHESIS:
            continue
        kids = _descendants(e.id, children)
        has_verification = any(k.type == EventType.VERIFICATION for k in kids)
        if not has_verification:
            conf = e.payload.get("confidence", 0)
            sev  = Severity.CRITICAL if conf >= 0.7 else Severity.WARNING
            findings.append(Finding(
                code       = FailureCode.UNVERIFIED_HYPOTHESIS,
                severity   = sev,
                title      = "Unverified hypothesis",
                detail     = f'Hypothesis "{str(e.payload.get("claim",""))[:80]}" '
                             f'(conf={conf}) was never verified.',
                event_id   = e.id,
                suggestion = "Add a verification event after gathering evidence.",
            ))
    return findings


def _check_hallucination_risk(
    events: list[Event],
    children: dict[UUID | None, list[Event]],
) -> list[Finding]:
    findings = []
    for e in events:
        if e.type != EventType.HYPOTHESIS:
            continue
        conf = e.payload.get("confidence", 0)
        if conf < 0.7:
            continue
        kids     = _descendants(e.id, children)
        evidence = [k for k in kids if k.type == EventType.EVIDENCE]
        if not evidence:
            findings.append(Finding(
                code       = FailureCode.HALLUCINATION_RISK,
                severity   = Severity.CRITICAL,
                title      = "Hallucination risk",
                detail     = f'High confidence ({conf}) hypothesis with zero evidence. '
                             f'Claim: "{str(e.payload.get("claim",""))[:80]}"',
                event_id   = e.id,
                suggestion = "Gather at least one evidence event before high-confidence conclusions.",
            ))
    return findings


def _check_decision_without_verify(
    events: list[Event],
    by_id:  dict[UUID, Event],
) -> list[Finding]:
    findings  = []
    verif_ids = {e.id for e in events if e.type == EventType.VERIFICATION}
    for e in events:
        if e.type != EventType.DECISION:
            continue
        ancestors = _ancestors_ids(e.id, by_id)
        if not ancestors.intersection(verif_ids):
            findings.append(Finding(
                code       = FailureCode.DECISION_WITHOUT_VERIFY,
                severity   = Severity.WARNING,
                title      = "Decision without verification",
                detail     = f'Action "{str(e.payload.get("action",""))[:80]}" '
                             f'was decided without any preceding verification.',
                event_id   = e.id,
                suggestion = "Verify your hypothesis before committing to an action.",
            ))
    return findings


def _check_contradicted_hypothesis(
    events:   list[Event],
    children: dict[UUID | None, list[Event]],
) -> list[Finding]:
    findings = []
    for e in events:
        if e.type != EventType.HYPOTHESIS:
            continue
        kids       = _descendants(e.id, children)
        supporting = sum(1 for k in kids if k.type == EventType.EVIDENCE and k.payload.get("supports"))
        refuting   = sum(1 for k in kids if k.type == EventType.EVIDENCE and not k.payload.get("supports"))
        verifs     = [k for k in kids if k.type == EventType.VERIFICATION]
        if refuting > 0 and verifs:
            for v in verifs:
                if v.payload.get("outcome") == "confirmed" and refuting >= supporting:
                    findings.append(Finding(
                        code       = FailureCode.CONTRADICTED_HYPOTHESIS,
                        severity   = Severity.CRITICAL,
                        title      = "Contradicted hypothesis confirmed",
                        detail     = f'Hypothesis confirmed despite {refuting} refuting vs '
                                     f'{supporting} supporting evidence.',
                        event_id   = v.id,
                        suggestion = "Review the verification logic — contradictory evidence was ignored.",
                    ))
    return findings


def _check_reasoning_loop(events: list[Event]) -> list[Finding]:
    findings = []
    hyp_claims = [
        str(e.payload.get("claim", "")).lower()[:60]
        for e in events if e.type == EventType.HYPOTHESIS
    ]
    from collections import Counter
    counts = Counter(hyp_claims)
    for claim, count in counts.items():
        if count >= 3:
            findings.append(Finding(
                code       = FailureCode.REASONING_LOOP,
                severity   = Severity.CRITICAL,
                title      = "Reasoning loop detected",
                detail     = f'Hypothesis "{claim[:60]}" appeared {count} times. Agent may be stuck.',
                suggestion = "Add a loop-breaking mechanism or inject new observations.",
            ))
    return findings


def _check_token_waste(events: list[Event]) -> list[Finding]:
    findings     = []
    llm_events   = [e for e in events if e.type == EventType.LLM_CALL]
    sem_events   = [e for e in events if e.type in SEMANTIC_TYPES]
    total_tokens = sum(
        e.payload.get("prompt_tokens", 0) + e.payload.get("completion_tokens", 0)
        for e in llm_events
    )
    # Heuristic: more than 500 tokens per semantic event is suspicious
    if sem_events and total_tokens > 0:
        ratio = total_tokens / len(sem_events)
        if ratio > 500 and len(llm_events) >= 2:
            findings.append(Finding(
                code       = FailureCode.TOKEN_WASTE,
                severity   = Severity.INFO,
                title      = "High token-to-reasoning ratio",
                detail     = f'{total_tokens} tokens produced only {len(sem_events)} '
                             f'semantic events ({int(ratio)} tok/event).',
                suggestion = "Consider shorter prompts or breaking the task into smaller steps.",
            ))
    return findings


def _check_orphan_evidence(
    events:  list[Event],
    by_id:   dict[UUID, Event],
) -> list[Finding]:
    findings = []
    for e in events:
        if e.type != EventType.EVIDENCE:
            continue
        parent = by_id.get(e.parent_id) if e.parent_id else None
        if parent is None or parent.type != EventType.HYPOTHESIS:
            findings.append(Finding(
                code       = FailureCode.ORPHAN_EVIDENCE,
                severity   = Severity.WARNING,
                title      = "Orphan evidence",
                detail     = f'Evidence "{str(e.payload.get("query",""))[:60]}" '
                             f'is not attached to a hypothesis.',
                event_id   = e.id,
                suggestion = "Evidence events should have a hypothesis as their parent.",
            ))
    return findings


def _check_missing_observation(events: list[Event]) -> list[Finding]:
    has_obs = any(e.type == EventType.OBSERVATION for e in events)
    if not has_obs and events:
        return [Finding(
            code       = FailureCode.MISSING_OBSERVATION,
            severity   = Severity.WARNING,
            title      = "No observation event",
            detail     = "Session has no root observation — agent is reasoning without grounding.",
            suggestion = "Start every session with an observation describing the task.",
        )]
    return []


# ---------------------------------------------------------------------------
# Health score
# ---------------------------------------------------------------------------

_PENALTY = {
    (FailureCode.HALLUCINATION_RISK,      Severity.CRITICAL): 25,
    (FailureCode.UNVERIFIED_HYPOTHESIS,   Severity.CRITICAL): 20,
    (FailureCode.CONTRADICTED_HYPOTHESIS, Severity.CRITICAL): 20,
    (FailureCode.REASONING_LOOP,          Severity.CRITICAL): 30,
    (FailureCode.DECISION_WITHOUT_VERIFY, Severity.WARNING):  10,
    (FailureCode.ORPHAN_EVIDENCE,         Severity.WARNING):   8,
    (FailureCode.MISSING_OBSERVATION,     Severity.WARNING):   5,
    (FailureCode.TOKEN_WASTE,             Severity.INFO):       3,
}


def _score(findings: list[Finding]) -> int:
    penalty = 0
    for f in findings:
        penalty += _PENALTY.get((f.code, f.severity), 5)
    return max(0, 100 - penalty)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def analyze(events: list[Event]) -> AnalysisResult:
    """
    Analyze a list of Forge events and return an AnalysisResult.

    This is a pure function — no I/O, no side effects.
    """
    by_id, children, parents = _build_dag(events)

    findings: list[Finding] = []
    findings += _check_missing_observation(events)
    findings += _check_unverified_hypothesis(events, by_id, children)
    findings += _check_hallucination_risk(events, children)
    findings += _check_decision_without_verify(events, by_id)
    findings += _check_contradicted_hypothesis(events, children)
    findings += _check_reasoning_loop(events)
    findings += _check_token_waste(events)
    findings += _check_orphan_evidence(events, by_id)

    # Sort: critical first
    findings.sort(key=lambda f: (0 if f.severity == Severity.CRITICAL else
                                  1 if f.severity == Severity.WARNING else 2))

    llm_events = [e for e in events if e.type == EventType.LLM_CALL]
    tokens     = sum(e.payload.get("prompt_tokens", 0) + e.payload.get("completion_tokens", 0)
                     for e in llm_events)
    latency    = sum(e.payload.get("latency_ms", 0) for e in llm_events)
    sem_count  = sum(1 for e in events if e.type in SEMANTIC_TYPES)

    return AnalysisResult(
        findings        = findings,
        health_score    = _score(findings),
        total_events    = len(events),
        semantic_count  = sem_count,
        technical_count = len(events) - sem_count,
        total_tokens    = tokens,
        total_latency   = latency,
    )
