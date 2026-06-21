# Forge — Mission

## The Question

> "What is the missing abstraction for the age of autonomous AI agents?"

We don't know the answer yet.
We have a hypothesis: **event sourcing + replay + diff**.

We will spend months testing it.
If it's wrong, we'll say so and pivot.
If it's right, we won't have built another app —
we'll have built a new primitive that other AI systems can build upon.

---

## The Ambition

Forge is not a startup.
Forge is not a framework.
Forge is not a wrapper.

Forge is a research project with a very specific goal:

**Define the event model for autonomous AI agents
the way Git defined the commit model for code
and OpenTelemetry defined the span model for services.**

Standards don't win because they're the best conceivable design.
They win because they model the right things
at the right level of abstraction
before the ecosystem fragments.

---

## What We're Building Toward

A world where:

- Every AI agent, regardless of framework, emits Forge events
- Any developer can inspect, replay, and diff an agent's reasoning
- "What did the agent do and why?" is a one-command question
- Debugging an agent feels like reading a Git log, not reading source code

---

## Core Hypothesis (falsifiable)

> The behavior of an autonomous AI agent can be fully explained
> by a causally-ordered, immutable sequence of six event types:
> Observation, Hypothesis, Evidence, Verification, Decision, Feedback.

Evidence that would prove this wrong:
- We encounter agent behaviors that cannot be expressed in these six types
- The model is too coarse to enable useful replay or diff
- Adoption fails because the model doesn't match how real agents work

---

## Principles (non-negotiable)

1. **Local first** — everything works offline, no cloud dependency
2. **Event sourcing** — immutable, causally-ordered, append-only
3. **Explainability** — no magic scores, every action inspectable
4. **Simplicity** — boring technology, no unnecessary abstractions
5. **Open source quality** — every change ship-worthy as a public project

---

## What We Will Not Build

- Another LLM wrapper
- Another agent framework
- Another orchestration library
- A SaaS dashboard
- A startup landing page

---

## Revision History

| Date       | Change                          |
|------------|---------------------------------|
| 2026-06-21 | Initial mission document        |
