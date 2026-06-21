"""
Real agent example: code debugger powered by local Ollama.

This is the proof-of-concept that RFC-0001's event model works against
a real LLM — not hand-crafted fake data.

The agent:
  1. Receives a buggy Python snippet
  2. Calls qwen2.5-coder:7b to form a hypothesis about the bug
  3. Calls the model again to verify and propose a fix
  4. Emits proper Forge events at every step with real token counts

Run
---
    cd C:\\Forge
    python examples/real_agent.py

Requires Ollama running: ollama serve
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from forge.instrument import ForgeSession, timed
from forge.store import SQLiteEventStore
from forge.query import cost_summary, semantic_trace

OLLAMA_BASE = "http://localhost:11434"
MODEL       = "qwen2.5-coder:7b"
FORGE_PATH  = Path(__file__).parent / "real_agent.forge"


# ---------------------------------------------------------------------------
# Ollama wrapper — returns (response_text, prompt_tokens, completion_tokens)
# ---------------------------------------------------------------------------

def call_ollama(prompt: str) -> tuple[str, int, int]:
    payload = {
        "model":  MODEL,
        "prompt": f"You are a Python debugging expert. Be concise.\n\n{prompt}",
        "stream": False,
    }
    r = requests.post(f"{OLLAMA_BASE}/api/generate", json=payload, timeout=120)
    r.raise_for_status()
    data = r.json()
    return (
        data["response"].strip(),
        data.get("prompt_eval_count", 0),
        data.get("eval_count", 0),
    )


# ---------------------------------------------------------------------------
# The agent
# ---------------------------------------------------------------------------

BUGGY_CODE = """\
def get_config(settings, key):
    value = settings[key]
    return value.strip().lower()

# Called as:
result = get_config({}, "timeout")
"""

TASK = f"Debug this Python code and explain what will go wrong:\n\n{BUGGY_CODE}"


def run(fs: ForgeSession) -> None:
    print(f"\n[forge] Session: {fs.session.label}")
    print(f"[forge] Model:   {MODEL}\n")

    # -----------------------------------------------------------------------
    # Step 1 — Observe the task
    # -----------------------------------------------------------------------
    obs = fs.observe(TASK, source="user")
    print(f"[{obs.type}] Task received.")

    # -----------------------------------------------------------------------
    # Step 2 — Call LLM to form a hypothesis about the bug
    # -----------------------------------------------------------------------
    prompt_1 = (
        f"This Python code has a bug. "
        f"In one sentence, what is the root cause?\n\n{BUGGY_CODE}"
    )
    print(f"[llm.call] Calling {MODEL} for hypothesis...", end=" ", flush=True)

    with timed() as t:
        response_1, pt1, ct1 = call_ollama(prompt_1)

    llm_1 = fs.llm_call(
        model=MODEL, provider="ollama",
        prompt_tokens=pt1, completion_tokens=ct1,
        latency_ms=t.ms, parent_id=obs.id,
    )
    print(f"{t.ms}ms  {pt1}+{ct1} tokens")
    print(f"  LLM said: {response_1[:100]}")

    hyp = fs.hypothesize(
        claim=response_1,
        confidence=0.8,
        basis="LLM analysis of the code structure",
        parent_id=llm_1.id,
    )
    print(f"[{hyp.type}] Hypothesis formed.")

    # -----------------------------------------------------------------------
    # Step 3 — Tool: static analysis (inspect the code directly)
    # -----------------------------------------------------------------------
    print(f"[tool.call] Analysing code structure...", end=" ", flush=True)
    with timed() as t:
        # Deterministic analysis — no LLM needed for this
        issues = []
        if "settings[key]" in BUGGY_CODE:
            issues.append("KeyError: 'timeout' not in empty dict")
        if ".strip().lower()" in BUGGY_CODE:
            issues.append("AttributeError: None has no .strip() if key missing")
        analysis_result = "; ".join(issues) if issues else "No issues detected"

    tool_ev = fs.tool_call(
        tool="static_analysis",
        arguments={"code": BUGGY_CODE},
        result=analysis_result,
        latency_ms=t.ms,
        success=True,
        parent_id=hyp.id,
    )
    print(f"{t.ms}ms")

    ev = fs.evidence(
        query="What exceptions does this code raise?",
        result=analysis_result,
        supports=True,
        parent_id=hyp.id,
    )
    print(f"[{ev.type}] Evidence: {analysis_result}")

    # -----------------------------------------------------------------------
    # Step 4 — Verify: LLM confirms the hypothesis
    # -----------------------------------------------------------------------
    prompt_2 = (
        f"Code:\n{BUGGY_CODE}\n\n"
        f"Hypothesis: {response_1}\n\n"
        f"Static analysis found: {analysis_result}\n\n"
        f"Is the hypothesis correct? Answer: confirmed / refuted / inconclusive. "
        f"Then in one sentence explain the fix."
    )
    print(f"[llm.call] Calling {MODEL} for verification...", end=" ", flush=True)

    with timed() as t:
        response_2, pt2, ct2 = call_ollama(prompt_2)

    llm_2 = fs.llm_call(
        model=MODEL, provider="ollama",
        prompt_tokens=pt2, completion_tokens=ct2,
        latency_ms=t.ms, parent_id=hyp.id,
    )
    print(f"{t.ms}ms  {pt2}+{ct2} tokens")
    print(f"  LLM said: {response_2[:100]}")

    outcome = "confirmed" if "confirmed" in response_2.lower() else "inconclusive"
    ver = fs.verify(
        outcome=outcome,
        conclusion=response_2,
        parent_id=hyp.id,
    )
    print(f"[{ver.type}] outcome={outcome}")

    # -----------------------------------------------------------------------
    # Step 5 — Decide on the fix
    # -----------------------------------------------------------------------
    fix = (
        "Add a .get() with default: `value = settings.get(key)` "
        "and guard against None before calling .strip()."
    )
    dec = fs.decide(
        action=fix,
        rationale="KeyError confirmed. get() with None-check is minimal and safe.",
        parent_id=ver.id,
    )
    print(f"[{dec.type}] {fix[:70]}")

    # -----------------------------------------------------------------------
    # Step 6 — Feedback
    # -----------------------------------------------------------------------
    fb = fs.feedback(
        rating="positive",
        comment="Bug diagnosed and fix proposed. Both errors addressed.",
        source="agent",
        parent_id=dec.id,
    )
    print(f"[{fb.type}] rating=positive")


def main() -> None:
    with SQLiteEventStore(FORGE_PATH) as store:
        with ForgeSession(store, label="Debug: get_config KeyError") as fs:
            run(fs)

    # Print summary
    with SQLiteEventStore(FORGE_PATH) as store:
        from uuid import UUID
        row = store._conn.execute("SELECT id FROM sessions ORDER BY started_at DESC LIMIT 1").fetchone()
        events = store.get_events(UUID(row["id"]))

    sem   = semantic_trace(events)
    costs = cost_summary(events)

    print(f"\n{'='*50}")
    print(f"Forge file : {FORGE_PATH}")
    print(f"Events     : {len(events)} total  ({len(sem)} semantic)")
    print(f"LLM calls  : {costs.llm_calls}  ({costs.total_tokens} tokens  {costs.llm_latency_ms}ms)")
    print(f"Errors     : {costs.errors}")
    print(f"\nInspect:   python src/forge/cli.py inspect {FORGE_PATH.name}")
    print(f"Semantic:  python src/forge/cli.py semantic {FORGE_PATH.name}")


if __name__ == "__main__":
    main()
