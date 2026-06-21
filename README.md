# Forge

> See what your AI agent was thinking — not just what it did.

Forge is a **local-first observability platform for AI agents**.
Every observation, hypothesis, and decision is recorded as an immutable event in a local SQLite file you can inspect, diff, and replay.

**Zero cloud. Zero vendor lock-in. Works with OpenAI, Ollama, or any OpenAI-compatible API.**

---

## What it looks like

```
forge inspect examples/agent.forge

 FORGE   Debug: get_config KeyError
 -- observed    user asked: "debug this Python code"
     -- llm call    qwen2.5-coder:7b  288 tok  768ms
         -- hypothesis  root cause is KeyError on missing key  conf=0.8
            +-- evidence   [+] code raises KeyError when key absent
            +-- llm call   qwen2.5-coder:7b  314 tok  1798ms
             -- verified   confirmed
                 -- decided    use dict.get() with a default value
```

Or as a full HTML report with a visual reasoning diagram:

```bash
forge export examples/agent.forge   # opens in browser
```

---

## Quick start

```bash
git clone https://github.com/trOnk12/forge
cd forge
pip install -e .
```

**Two lines to instrument any LLM agent:**

```python
import forge
from forge.instrument import ForgeSession
from forge.store import SQLiteEventStore
from openai import OpenAI

client = OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")

with SQLiteEventStore("session.forge") as store:
    with ForgeSession(store, label="my task") as session:
        forge.wrap(client)   # auto-instruments every LLM call below

        # Your agent code -- no other changes needed
        resp = client.chat.completions.create(
            model="qwen2.5-coder:7b",
            messages=[{"role": "user", "content": "Fix this bug..."}]
        )
```

Every `client.chat.completions.create()` call automatically emits a `llm.call` event.

---

## CLI commands

```bash
forge                              # what is this tool?
forge inspect  session.forge       # causal tree -- all events
forge semantic session.forge       # reasoning only (strip LLM noise)
forge cost     session.forge       # token usage + latency breakdown
forge diff     a.forge b.forge     # compare reasoning shape of two sessions
forge export   session.forge       # interactive HTML report, opens in browser
```

---

## android-ai: AI code review for Android devs

Forge ships with a practical daily-use tool for Android development.
Every review is fully recorded -- you can always see *why* the AI gave that verdict.

```bash
android-ai review UserViewModel.kt   # review a Kotlin file
android-ai crash  logcat.txt         # diagnose a crash from logcat
android-ai pr                        # review current git diff before pushing
android-ai history                   # browse past sessions
```

**100% local** -- uses Ollama, no code ever leaves your machine. Safe for work repos.

**Android Studio integration:**

```powershell
.\install.ps1
# Restart Android Studio -> right-click .kt -> External Tools -> Forge: Review File
```

---

## The event model

Nine immutable event types, two layers:

**Semantic** (what the agent *reasoned*):
`observation` -> `hypothesis` -> `evidence` -> `verification` -> `decision` -> `feedback`

**Technical** (what *happened*):
`llm.call` | `tool.call` | `error`

Events form a **causal DAG** via parent references.

---

## Why local-first?

Every existing AI observability tool (LangSmith, Weave, Helicone, Arize) requires a cloud account.
Your agent reasoning -- including the code it reads, the prompts it constructs -- goes to a third-party server.

Forge stores everything in a single `.forge` file on your machine.
A `.forge` file is a standard SQLite database. Open it with any SQLite client.

---

## Design principles

1. **Local first** -- everything works offline, no cloud dependency
2. **Immutable events** -- append-only, causally-ordered, never modified
3. **Two layers** -- semantic (reasoning) and technical (implementation) kept separate
4. **Explainability** -- no magic scores; every action is directly inspectable
5. **Boring technology** -- SQLite, Python dataclasses, no frameworks

---

## The research question

> What is the missing abstraction for the age of autonomous AI agents?

Our hypothesis: a causally-ordered, immutable event log is to AI agents what Git is to code and OpenTelemetry is to services.

Forge is the attempt to find out.

---

## License

MIT
