# RFC-0005: Replay and Structural Compatibility

| Field      | Value                        |
|------------|------------------------------|
| Status     | Draft                        |
| Created    | 2026-06-21                   |
| Depends on | RFC-0001, RFC-0002, RFC-0004 |

---

## Abstract

This RFC defines the Forge replay model: a mechanism for saving a session's
semantic structure as a fixture and asserting future agent runs remain
structurally compatible with it.

---

## 1. The Problem

After the event model and storage are in place, the next natural question is:

> "I changed my agent's system prompt. Did it break anything?"

Without Forge, you re-run the agent, squint at the output, and guess.

With Forge, you have a saved trace. The question becomes precise:
**does the new run's semantic structure match the saved one?**

This is regression testing for agent reasoning — not for outputs
(which are non-deterministic), but for reasoning shape (which should be stable).

---

## 2. What "Compatible" Means

Two sessions are **structurally compatible** if their semantic event type
sequences are identical. Technical events (llm.call, tool.call, error) are
ignored — latency and token counts vary; that is expected.

Payload content is also ignored. "The agent still forms a hypothesis before
deciding" is a meaningful invariant. "The hypothesis contains exactly these
words" is fragile and useless as a regression signal.

Compatible:
```
Session A:  observation → hypothesis → evidence → verification → decision → feedback
Session B:  observation → hypothesis → evidence → verification → decision → feedback
```

Incompatible — missing step:
```
Session A:  observation → hypothesis → evidence → verification → decision → feedback
Session B:  observation → hypothesis → verification → decision → feedback
                                     ^ evidence skipped — agent took a shortcut
```

Incompatible — new step:
```
Session A:  observation → hypothesis → decision → feedback
Session B:  observation → hypothesis → evidence → decision → feedback
                                     ^ agent now gathers evidence it didn't before
```

Both incompatibilities are meaningful signals — not noise.

---

## 3. The Fixture Format

A fixture is a minimal JSON file:

```json
{
  "forge_version": "0.1.0",
  "label":         "Debug: get_config KeyError",
  "created_at":    "2026-06-21T14:00:00Z",
  "sequence":      ["observation", "hypothesis", "evidence",
                    "verification", "decision", "feedback"]
}
```

The fixture records only the semantic sequence — nothing else. It is
human-readable and diffable with standard tools.

---

## 4. CLI Surface

```
forge snapshot <file.forge>                 # print structure to stdout
forge snapshot <file.forge> --out <fixture> # save to fixture file
forge check    <file.forge> --fixture <fixture> # exit 0 if compatible, 1 if not
```

`forge check` is designed for use in CI:

```yaml
- run: python examples/real_agent.py
- run: forge check examples/real_agent.forge --fixture fixtures/debug_agent.json
```

---

## 5. Non-Goals

- No content-level comparison (payload text)
- No time-based replay (re-running an agent from a checkpoint)
- No fuzzy matching (compatible = exact structural match)
- No auto-updating fixtures (must be explicit)
