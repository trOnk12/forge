"""
delegate.py — Non-interactive local AI delegation for Forge development.

Sends a single prompt to a local Ollama model and prints the response to stdout.
Designed to be called from shell pipelines and Copilot tool calls.

Usage
-----
    python scripts/delegate.py "Write docstrings for this function: ..."
    python scripts/delegate.py "Generate test stubs for:" --context src/forge/query.py
    python scripts/delegate.py "Describe this module in one paragraph" --context src/forge/model.py --model llama3.1:8b
    cat some_file.py | python scripts/delegate.py "Review this code for bugs"

Models
------
    qwen2.5-coder:7b   (default) — code tasks: boilerplate, stubs, docstrings, refactoring
    llama3.1:8b                  — prose tasks: summaries, descriptions, plain-English explanation
    deepseek-r1:8b               — hard reasoning: tradeoff analysis, architecture critique

Exit codes
----------
    0 — success
    1 — Ollama unreachable or request failed
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import requests

OLLAMA_BASE   = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5-coder:7b"

SYSTEM_PROMPTS = {
    "qwen2.5-coder:7b": (
        "You are an expert Python developer. "
        "Output only the requested code or text — no explanations unless asked. "
        "No markdown fences unless the output is a complete file."
    ),
    "llama3.1:8b": (
        "You are a clear, concise technical writer. "
        "Output only the requested text. Be direct."
    ),
    "deepseek-r1:8b": (
        "You are a careful software architect. "
        "Reason step by step, then give a clear conclusion."
    ),
}


def complete(prompt: str, model: str) -> str:
    system = SYSTEM_PROMPTS.get(model, "You are a helpful assistant. Be concise.")
    full_prompt = f"System: {system}\n\nHuman: {prompt}\n\nAssistant:"

    try:
        response = requests.post(
            f"{OLLAMA_BASE}/api/generate",
            json={"model": model, "prompt": full_prompt, "stream": True},
            stream=True,
            timeout=120,
        )
        response.raise_for_status()
    except requests.exceptions.ConnectionError:
        print("ERROR: Ollama not reachable at http://localhost:11434", file=sys.stderr)
        print("Run:  ollama serve", file=sys.stderr)
        sys.exit(1)
    except requests.exceptions.RequestException as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)

    result = []
    for line in response.iter_lines():
        if line:
            chunk = json.loads(line)
            result.append(chunk["response"])
            if chunk.get("done"):
                break

    return "".join(result).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Delegate a task to a local Ollama model.")
    parser.add_argument("prompt", nargs="?", default=None,
                        help="The task prompt. Reads from stdin if omitted.")
    parser.add_argument("--context", "-c", action="append", default=[],
                        metavar="FILE",
                        help="File(s) to append as context. Can be used multiple times.")
    parser.add_argument("--model", "-m", default=DEFAULT_MODEL,
                        choices=list(SYSTEM_PROMPTS.keys()),
                        help=f"Model to use (default: {DEFAULT_MODEL})")

    args = parser.parse_args()

    # Prompt: argument, or stdin if piped
    if args.prompt:
        prompt = args.prompt
    elif not sys.stdin.isatty():
        prompt = sys.stdin.read().strip()
    else:
        print("ERROR: provide a prompt or pipe input", file=sys.stderr)
        sys.exit(1)

    # Append context files
    for path_str in args.context:
        path = Path(path_str)
        if not path.exists():
            print(f"WARNING: context file not found: {path}", file=sys.stderr)
            continue
        content = path.read_text(encoding="utf-8")
        prompt += f"\n\n--- {path} ---\n{content}"

    result = complete(prompt, args.model)
    print(result)


if __name__ == "__main__":
    main()
