"""
examples/auto_agent.py — RFC-0006 demo.

Before RFC-0006, you had to manually emit every llm.call event:

    with t:
        resp = requests.post(...)
    session.llm_call(model=..., prompt_tokens=..., latency_ms=t.ms, ...)

After RFC-0006, two lines at startup instrument everything automatically:

    forge.set_active(session)   # or: use `with ForgeSession(...) as session:`
    forge.wrap(client)          # patches client.chat.completions.create

Every subsequent call to client.chat.completions.create() auto-emits an
llm.call event. The agent code is completely unaware of Forge.
"""

from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import forge
from forge.instrument import ForgeSession
from forge.store import SQLiteEventStore
from openai import OpenAI

STORE_PATH = Path(__file__).parent / "auto_agent.forge"

client = OpenAI(
    base_url="http://localhost:11434/v1",
    api_key="ollama",
)

with SQLiteEventStore(STORE_PATH) as store:
    with ForgeSession(store, label="Auto-instrumented agent") as session:

        # RFC-0006: one call instruments all LLM calls below
        forge.wrap(client)

        # --- Agent starts. No Forge code below this line. ----------------

        obs = session.observe(
            "Explain what a context variable is in Python in one sentence.",
            source="user",
        )

        resp1 = client.chat.completions.create(
            model="qwen2.5-coder:7b",
            messages=[{"role": "user", "content": "Explain what a context variable is in Python in one sentence."}],
        )
        answer = resp1.choices[0].message.content.strip()
        print(f"Answer: {answer[:100]}")

        hyp = session.hypothesize(
            claim=answer[:120],
            confidence=0.9,
            basis="LLM response",
            parent_id=obs.id,
        )

        resp2 = client.chat.completions.create(
            model="qwen2.5-coder:7b",
            messages=[
                {"role": "user",   "content": "Explain what a context variable is in Python in one sentence."},
                {"role": "assistant", "content": answer},
                {"role": "user",   "content": "Give a 3-line code example."},
            ],
        )
        example = resp2.choices[0].message.content.strip()
        print(f"Example: {example[:100]}")

        ev = session.evidence(
            query="Does the example match the definition?",
            result=example[:200],
            supports=True,
            parent_id=hyp.id,
        )

        session.verify(
            outcome="confirmed",
            conclusion="Definition and example are consistent.",
            parent_id=hyp.id,
        )

        session.decide(
            action="Use contextvars.ContextVar for per-task state isolation.",
            rationale="Confirmed by LLM explanation and code example.",
            parent_id=hyp.id,
        )

print(f"\nSaved to {STORE_PATH}")
print("Run: forge inspect examples/auto_agent.forge")
