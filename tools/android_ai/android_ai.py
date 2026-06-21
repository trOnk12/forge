#!/usr/bin/env python3
"""
android-ai — AI assistant for Android development, powered by Forge.

Every run is recorded as a Forge session so you can inspect, diff,
and understand how the AI reasons about your code over time.

Usage
-----
    android-ai review  <file.kt>         Review Kotlin code
    android-ai crash   <logcat.txt>      Diagnose crash / exception
    android-ai explain <file.kt>         Explain what this code does
    android-ai history                   List recent sessions
    android-ai last                      Open last session in browser

Sessions are saved to: ~/.android-ai/
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# Make forge importable from C:\Forge\src
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import typer
from openai import OpenAI
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

import forge
from forge.instrument import ForgeSession
from forge.store import SQLiteEventStore

from prompts import REVIEW_SYSTEM, CRASH_SYSTEM, EXPLAIN_SYSTEM, PR_SYSTEM

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

STORE_DIR   = Path.home() / ".android-ai"
STORE_DIR.mkdir(exist_ok=True)

OLLAMA_URL  = "http://localhost:11434/v1"
DEFAULT_MODEL = "qwen2.5-coder:7b"

app     = typer.Typer(name="android-ai", add_completion=False,
                      help="AI assistant for Android dev. Every run recorded by Forge.")
console = Console()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _client(model: str) -> OpenAI:
    if "claude" in model or "gpt" in model:
        return OpenAI()   # uses OPENAI_API_KEY / ANTHROPIC_API_KEY
    return OpenAI(base_url=OLLAMA_URL, api_key="ollama")


def _forge_path(label: str) -> Path:
    from datetime import datetime
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = re.sub(r"[^a-z0-9]+", "_", label.lower())[:30]
    return STORE_DIR / f"{ts}_{safe}.forge"


def _parse_response(text: str) -> dict[str, str]:
    """Parse structured LLM response into sections."""
    sections: dict[str, str] = {}
    current = None
    buf: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        for key in ("OBSERVATION", "HYPOTHESIS", "EVIDENCE", "VERDICT", "RECOMMENDATION", "DETAILS"):
            if line.startswith(f"{key}:"):
                if current:
                    sections[current] = "\n".join(buf).strip()
                current = key
                buf = [line[len(key)+1:].strip()]
                break
        else:
            if current:
                buf.append(line)
    if current:
        sections[current] = "\n".join(buf).strip()
    return sections


def _run(
    command:    str,
    file_path:  Path,
    model:      str,
    system:     str,
) -> Path:
    if not file_path.exists():
        console.print(f"[red]File not found:[/red] {file_path}")
        raise typer.Exit(1)

    content  = file_path.read_text(encoding="utf-8", errors="replace")
    label    = f"{command}: {file_path.name}"
    out_path = _forge_path(label)

    client = _client(model)

    console.print(f"\n[dim]Forge session:[/dim] {out_path.name}")
    console.print(f"[dim]Model:[/dim] {model}  [dim]File:[/dim] {file_path.name} ({len(content)} chars)\n")

    with SQLiteEventStore(out_path) as store:
        with ForgeSession(store, label=label) as session:

            # RFC-0006: auto-instrument — no manual llm_call() needed
            forge.wrap(client)

            # --- Semantic layer ---

            obs = session.observe(
                content=f"{command.upper()} REQUEST\n\nFile: {file_path.name}\n\n{content[:3000]}",
                source="developer",
            )

            console.print("[dim]Calling AI...[/dim]")

            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system",  "content": system},
                    {"role": "user",    "content": content[:6000]},
                ],
            )

            raw    = resp.choices[0].message.content.strip()
            parsed = _parse_response(raw)

            # Map structured response onto Forge semantic events
            claim = parsed.get("HYPOTHESIS", raw[:120])
            hyp   = session.hypothesize(
                claim      = claim,
                confidence = 0.85,
                basis      = f"LLM analysis of {file_path.name}",
                parent_id  = obs.id,
            )

            evidence_text = parsed.get("EVIDENCE", "")
            for line in evidence_text.splitlines():
                line = line.strip().lstrip("- ").strip()
                if line:
                    session.evidence(
                        query    = line[:120],
                        result   = "found in source",
                        supports = True,
                        parent_id = hyp.id,
                    )

            verdict = parsed.get("VERDICT", "confirmed").lower()
            session.verify(
                outcome    = "confirmed" if verdict in ("confirmed", "looks-good") else "needs-work",
                conclusion = parsed.get("RECOMMENDATION", claim)[:200],
                parent_id  = hyp.id,
            )

            rec = parsed.get("RECOMMENDATION", "")
            if rec:
                session.decide(
                    action    = rec[:200],
                    rationale = parsed.get("DETAILS", "")[:300],
                    parent_id = hyp.id,
                )

    # Display result in terminal
    _display(command, file_path.name, parsed, raw)

    # Auto-generate rich HTML report and open in browser
    _export_html(out_path, label, content, file_path.name)

    console.print(f"\n[dim]Session:[/dim] {out_path}")
    console.print(f"[dim]Inspect:[/dim] forge inspect {out_path}\n")

    return out_path


def _export_html(forge_path: Path, label: str, source: str, filename: str) -> None:
    """Generate rich HTML review report and open in browser."""
    try:
        import sys, os, webbrowser
        forge_src = str(Path(__file__).parent.parent.parent / "src")
        if forge_src not in sys.path:
            sys.path.insert(0, forge_src)
        from forge.store import SQLiteEventStore
        from forge.review_export import render_review_html
        from uuid import UUID

        with SQLiteEventStore(forge_path) as store:
            rows = store._conn.execute(
                "SELECT id FROM sessions ORDER BY started_at DESC"
            ).fetchone()
            if not rows:
                return
            events = store.get_events(UUID(rows[0]))

        html_str  = render_review_html(label, events, source, filename)
        html_path = forge_path.with_suffix(".html")
        html_path.write_text(html_str, encoding="utf-8")
        console.print(f"[green]Report:[/green]  {html_path}")
        webbrowser.open(html_path.resolve().as_uri())
    except Exception as e:
        console.print(f"[dim]HTML export skipped: {e}[/dim]")


def _display(command: str, filename: str, parsed: dict, raw: str) -> None:
    if not parsed:
        console.print(Panel(raw, title=filename, border_style="blue"))
        return

    t = Text()
    if "HYPOTHESIS" in parsed:
        t.append("Hypothesis\n", style="bold yellow")
        t.append(parsed["HYPOTHESIS"] + "\n\n")
    if "EVIDENCE" in parsed:
        t.append("Evidence\n", style="bold blue")
        for line in parsed["EVIDENCE"].splitlines():
            line = line.strip().lstrip("- ").strip()
            if line:
                t.append(f"  + {line}\n", style="steel_blue1")
        t.append("\n")
    if "VERDICT" in parsed:
        v = parsed["VERDICT"].lower()
        colour = "green" if "good" in v or "confirmed" in v else "red" if "fail" in v else "yellow"
        t.append("Verdict  ", style="bold")
        t.append(parsed["VERDICT"] + "\n\n", style=colour)
    if "RECOMMENDATION" in parsed:
        t.append("Recommendation\n", style="bold magenta")
        t.append(parsed["RECOMMENDATION"] + "\n\n")
    if "DETAILS" in parsed:
        t.append(parsed["DETAILS"], style="dim")

    console.print(Panel(t, title=f"[bold]{command}: {filename}[/bold]", border_style="blue"))


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

@app.command()
def review(
    file:  Path = typer.Argument(..., help="Kotlin file to review"),
    model: str  = typer.Option(DEFAULT_MODEL, "--model", "-m", help="LLM model"),
):
    """Review Kotlin code — correctness, idioms, Android best practices."""
    _run("review", file, model, REVIEW_SYSTEM)


@app.command()
def crash(
    file:  Path = typer.Argument(..., help="Logcat / stacktrace file"),
    model: str  = typer.Option(DEFAULT_MODEL, "--model", "-m", help="LLM model"),
):
    """Diagnose a crash or exception from logcat output."""
    _run("crash", file, model, CRASH_SYSTEM)


@app.command()
def explain(
    file:  Path = typer.Argument(..., help="Kotlin file to explain"),
    model: str  = typer.Option(DEFAULT_MODEL, "--model", "-m", help="LLM model"),
):
    """Explain what a Kotlin file does."""
    _run("explain", file, model, EXPLAIN_SYSTEM)


@app.command()
def pr(
    model: str = typer.Option(DEFAULT_MODEL, "--model", "-m", help="LLM model"),
):
    """Review current git diff — what changed and what's risky."""
    import subprocess
    result = subprocess.run(
        ["git", "diff", "HEAD"],
        capture_output=True, text=True, cwd=Path.cwd()
    )
    diff_text = result.stdout.strip()
    if not diff_text:
        result = subprocess.run(
            ["git", "diff", "--cached"],
            capture_output=True, text=True, cwd=Path.cwd()
        )
        diff_text = result.stdout.strip()
    if not diff_text:
        console.print("[yellow]No changes found (git diff is empty).[/yellow]")
        raise typer.Exit(0)

    # Write diff to temp file and reuse _run
    import tempfile
    with tempfile.NamedTemporaryFile(mode="w", suffix=".diff",
                                     delete=False, encoding="utf-8") as f:
        f.write(diff_text)
        tmp = Path(f.name)
    try:
        _run("pr-review", tmp, model, PR_SYSTEM)
    finally:
        tmp.unlink(missing_ok=True)


@app.command()
def history():
    """List recent android-ai sessions."""
    files = sorted(STORE_DIR.glob("*.forge"), reverse=True)[:20]
    if not files:
        console.print("[dim]No sessions yet. Run: android-ai review <file.kt>[/dim]")
        return
    console.print(f"\n[bold]Recent sessions[/bold]  [dim]{STORE_DIR}[/dim]\n")
    for f in files:
        size = f.stat().st_size // 1024
        console.print(f"  [cyan]{f.stem[:55]}[/cyan]  [dim]{size}KB[/dim]")
        console.print(f"  [dim]  forge inspect {f}[/dim]")
        console.print(f"  [dim]  forge export  {f}[/dim]")
    console.print()


@app.command()
def last():
    """Open the last session as an interactive HTML report in browser."""
    files = sorted(STORE_DIR.glob("*.forge"), reverse=True)
    if not files:
        console.print("[dim]No sessions yet.[/dim]")
        return
    import subprocess
    env_path = str(Path(sys.executable).parent)
    subprocess.run(
        [sys.executable, "-m", "forge.cli", "export", str(files[0])],
        env={**__import__("os").environ, "PYTHONPATH": str(Path(__file__).parent.parent.parent / "src")}
    )


if __name__ == "__main__":
    app()
