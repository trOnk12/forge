"""
Forge auto-instrumentation — RFC-0006.

Wraps any OpenAI-compatible client so every chat completion automatically
emits an llm.call event. Zero changes to agent code beyond two lines:

    forge.set_active(session)
    forge.wrap(client)

Works with OpenAI, Ollama (openai-compat mode), and any provider that
exposes client.chat.completions.create().
"""

from __future__ import annotations

import time
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from forge.instrument import ForgeSession

# ---------------------------------------------------------------------------
# Active session context variable
# ---------------------------------------------------------------------------

_active: ContextVar[ForgeSession | None] = ContextVar("forge_active", default=None)


def set_active(session: ForgeSession) -> None:
    """Register session as the current active Forge session for this context."""
    _active.set(session)


def get_active() -> ForgeSession | None:
    """Return the active ForgeSession, or None if none has been set."""
    return _active.get()


# ---------------------------------------------------------------------------
# Client wrapper
# ---------------------------------------------------------------------------

def wrap(client: Any, session: ForgeSession | None = None) -> None:
    """
    Monkey-patch an OpenAI-compatible client to auto-emit llm.call events.

    Parameters
    ----------
    client:
        An openai.OpenAI (or compatible) instance.
    session:
        Explicit ForgeSession. Falls back to forge.get_active() if omitted.

    The original response is returned unchanged — the wrapper is transparent.
    Non-streaming only (stream=True calls are passed through unwrapped).
    """
    original_create = client.chat.completions.create

    def _wrapped_create(*args: Any, **kwargs: Any) -> Any:
        # Streaming: pass through — we can't intercept without consuming the stream
        if kwargs.get("stream"):
            return original_create(*args, **kwargs)

        active = session or get_active()

        t0  = time.perf_counter()
        resp = original_create(*args, **kwargs)
        ms  = int((time.perf_counter() - t0) * 1000)

        if active is not None:
            _emit_llm_event(active, kwargs, resp, ms)

        return resp

    client.chat.completions.create = _wrapped_create


def _emit_llm_event(
    session:  ForgeSession,
    kwargs:   dict[str, Any],
    response: Any,
    ms:       int,
) -> None:
    """Extract metadata from response and emit an llm.call event."""
    model = getattr(response, "model", None) or kwargs.get("model", "unknown")

    usage  = getattr(response, "usage", None)
    prompt_tok     = getattr(usage, "prompt_tokens",     0) if usage else 0
    completion_tok = getattr(usage, "completion_tokens", 0) if usage else 0

    # Provider from base_url if available, else infer from model name
    base_url = str(getattr(getattr(session._store, "_path", None), "", "") or "")
    provider = _infer_provider(model, kwargs)

    session.llm_call(
        model             = model,
        provider          = provider,
        prompt_tokens     = prompt_tok,
        completion_tokens = completion_tok,
        latency_ms        = ms,
        parent_id         = session.last_id,
    )


def _infer_provider(model: str, kwargs: dict[str, Any]) -> str:
    if "gpt" in model:
        return "openai"
    if "claude" in model:
        return "anthropic"
    if "gemini" in model:
        return "google"
    return "ollama"
