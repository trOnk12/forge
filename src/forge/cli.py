"""
Forge CLI — inspect .forge session files in the terminal.

Commands
--------
    forge inspect <file>              causal tree — all events
    forge semantic <file>             reasoning tree — semantic events only
    forge cost <file>                 token + latency summary
    forge diff <file_a> <file_b>      structural diff of two sessions
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import UUID

import typer
from rich import box
from rich.rule import Rule
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

sys.path.insert(0, str(Path(__file__).parent.parent))

from forge.model import Event, EventType, SEMANTIC_TYPES
from forge.store import SQLiteEventStore
from forge.query import semantic_trace, cost_summary, diff
from forge.analyze import analyze, Severity

app     = typer.Typer(name="forge", help="Inspect .forge session files.", add_completion=False,
                     invoke_without_command=True)
console = Console()


@app.callback()
def main(ctx: typer.Context) -> None:
    """Show landing screen when forge is run with no subcommand."""
    if ctx.invoked_subcommand is None:
        _landing()

# ---------------------------------------------------------------------------
# Visual identity per event type
# ---------------------------------------------------------------------------

_STYLE: dict[EventType, tuple[str, str]] = {
    # (colour, full label shown in tree)
    EventType.OBSERVATION:  ("cyan",         "observed"),
    EventType.HYPOTHESIS:   ("yellow",       "hypothesis"),
    EventType.EVIDENCE:     ("steel_blue1",  "evidence"),
    EventType.VERIFICATION: ("green",        "verified"),
    EventType.DECISION:     ("magenta",      "decided"),
    EventType.FEEDBACK:     ("bright_green", "feedback"),
    EventType.LLM_CALL:     ("grey50",       "llm call"),
    EventType.TOOL_CALL:    ("grey46",       "tool call"),
    EventType.ERROR:        ("red",          "error"),
}


def _badge(event: Event) -> Text:
    colour, label = _STYLE.get(event.type, ("white", "???"))
    t = Text()
    t.append(f" {label} ", style=f"bold {colour} on grey15")
    return t


def _summary(event: Event, width: int = 55) -> str:
    p = event.payload
    if event.type == EventType.OBSERVATION:
        content = str(p.get("content", "")).replace("\n", " ")
        return f'[dim]src=[/dim]{p.get("source","?")}  {content[:width]}'
    if event.type == EventType.HYPOTHESIS:
        conf = f'  [dim]conf=[/dim]{p["confidence"]}' if "confidence" in p else ""
        return f'{str(p.get("claim",""))[:width]}{conf}'
    if event.type == EventType.EVIDENCE:
        sup = "[green]+[/green]" if p.get("supports") else "[red]-[/red]"
        return f'{sup} {str(p.get("query",""))[:width]}'
    if event.type == EventType.VERIFICATION:
        icon = "[green]confirmed[/green]" if p.get("outcome") == "confirmed" else f'[yellow]{p.get("outcome","?")}[/yellow]'
        conc = str(p.get("conclusion", ""))[:width - 15].replace("\n", " ")
        return f'{icon}  {conc}'
    if event.type == EventType.DECISION:
        return str(p.get("action", ""))[:width]
    if event.type == EventType.FEEDBACK:
        rating = p.get("rating", "?")
        colour = "green" if rating == "positive" else "red" if rating == "negative" else "yellow"
        return f'[{colour}]{rating}[/{colour}]  {str(p.get("comment",""))[:width - 12]}'
    if event.type == EventType.LLM_CALL:
        tok = p.get("prompt_tokens", 0) + p.get("completion_tokens", 0)
        ms  = p.get("latency_ms", 0)
        return f'[dim]{p.get("model","?")}[/dim]  {tok} tok  [dim]{ms}ms[/dim]'
    if event.type == EventType.TOOL_CALL:
        ok  = "[green]ok[/green]" if p.get("success") else "[red]FAILED[/red]"
        ms  = p.get("latency_ms", 0)
        arg = str(list(p.get("arguments", {}).values())[:1])[1:-1].strip("'\"")[:20]
        return f'[dim]{p.get("tool","?")}[/dim]({arg})  {ok}  [dim]{ms}ms[/dim]'
    if event.type == EventType.ERROR:
        rec = "[yellow]recoverable[/yellow]" if p.get("recoverable") else "[red]fatal[/red]"
        return f'[red]{p.get("error_type","?")}[/red]: {str(p.get("message",""))[:40]}  {rec}'
    return str(p)[:width]


def _node_text(event: Event) -> Text:
    t = Text.assemble(_badge(event), " ", Text.from_markup(_summary(event)))
    return t


# ---------------------------------------------------------------------------
# Tree builder
# ---------------------------------------------------------------------------

def _build_tree(
    events:     list[Event],
    label:      str,
    show_types: set[EventType] | None = None,
) -> Tree:
    """
    Build a rich Tree from the causal DAG.
    show_types: if set, only render those types (others become invisible connectors).
    """
    by_id:       dict[UUID, Event]       = {e.id: e for e in events}
    children:    dict[UUID | None, list[Event]] = {}
    for e in events:
        children.setdefault(e.parent_id, []).append(e)

    root_tree = Tree(
        Text.assemble(
            Text(" FORGE ", style="bold white on dark_blue"),
            "  ",
            Text.from_markup(label),
        ),
        guide_style="dim blue",
    )

    def add_children(node: Tree, parent_id: UUID | None) -> None:
        for event in children.get(parent_id, []):
            if show_types and event.type not in show_types:
                # invisible connector — still recurse so children aren't lost
                add_children(node, event.id)
            else:
                colour = _STYLE.get(event.type, ("white", ""))[0]
                child_node = node.add(_node_text(event), guide_style=f"dim {colour}")
                add_children(child_node, event.id)

    add_children(root_tree, None)
    return root_tree


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load(path: Path) -> tuple[str, list[Event]]:
    if not path.exists():
        console.print(f"[red]File not found:[/red] {path}")
        raise typer.Exit(1)
    with SQLiteEventStore(path) as store:
        rows = store._conn.execute("SELECT id, label FROM sessions ORDER BY started_at DESC").fetchall()
        if not rows:
            console.print("[red]No sessions found.[/red]")
            raise typer.Exit(1)
        session_id_str, label = rows[0]
        events = store.get_events(UUID(session_id_str))
    return label or path.stem, events


def _legend() -> Table:
    t = Table(box=None, show_header=False, padding=(0, 1))
    t.add_column(no_wrap=True)
    t.add_column(no_wrap=True)
    t.add_column(no_wrap=True)
    pairs = list(_STYLE.items())
    mid   = (len(pairs) + 1) // 2
    for (ta, (ca, la)), (tb, (cb, lb)) in zip(pairs[:mid], pairs[mid:]):
        t.add_row(
            Text.assemble(Text(f" {la} ", style=f"bold {ca} on grey15"), f"  {ta.value}"),
            "   ",
            Text.assemble(Text(f" {lb} ", style=f"bold {cb} on grey15"), f"  {tb.value}"),
        )
    return t


# ---------------------------------------------------------------------------
# Landing screen
# ---------------------------------------------------------------------------

def _landing() -> None:
    from rich.padding import Padding

    console.print()
    console.print(Panel.fit(
        "[bold white] FORGE [/bold white]",
        border_style="dark_blue",
        padding=(0, 4),
    ))
    console.print()
    console.print("  [bold]What is Forge?[/bold]")
    console.print()
    console.print("  Forge records [cyan]what your AI agent was thinking[/cyan] -- not just what it did.")
    console.print("  Every observation, assumption, and decision is captured as an event")
    console.print("  and stored in a local file you can inspect, diff, and replay.")
    console.print()
    console.print("  " + "-" * 70, style="dim")
    console.print()
    console.print("  [bold]What you see in [cyan]forge inspect[/cyan]:[/bold]")
    console.print()

    example = Tree(
        Text.assemble(Text(" FORGE ", style="bold white on dark_blue"), "  Debug: KeyError in get_config"),
        guide_style="dim blue",
    )
    n1 = example.add(Text.assemble(Text(" observed ", style="bold cyan on grey15"),  "  user asked: \"debug this Python code\""))
    n2 = n1.add(Text.assemble(Text(" llm call ", style="bold grey50 on grey15"),  "  qwen2.5  113 tokens  768ms"))
    n3 = n2.add(Text.assemble(Text(" hypothesis ", style="bold yellow on grey15"), "  root cause is KeyError on missing key  conf=0.8"))
    n3.add(Text.assemble(Text(" evidence ", style="bold steel_blue1 on grey15"),   "  [+] code raises KeyError when key absent"))
    n4 = n3.add(Text.assemble(Text(" verified ", style="bold green on grey15"),    "  confirmed"))
    n4.add(Text.assemble(Text(" decided ", style="bold magenta on grey15"),         "  use dict.get() with a default value"))
    console.print(Padding(example, (0, 4)))

    console.print()
    console.print("  Each node is one step in the agent's reasoning, linked to its cause.")
    console.print()
    console.print("  " + "-" * 70, style="dim")
    console.print()
    console.print("  [bold]Commands:[/bold]")
    console.print()
    console.print("  [cyan]forge inspect[/cyan]  [dim]<file.forge>[/dim]       Full causal tree - what the agent did and why")
    console.print("  [cyan]forge semantic[/cyan] [dim]<file.forge>[/dim]       Reasoning only - hide LLM/tool noise")
    console.print("  [cyan]forge cost[/cyan]     [dim]<file.forge>[/dim]       Token usage and latency per LLM call")
    console.print("  [cyan]forge diff[/cyan]     [dim]<a.forge> <b.forge>[/dim]  Compare reasoning shape of two sessions")
    console.print()
    console.print("  [bold]Quick start:[/bold]")
    console.print()
    console.print("  [dim]$[/dim] python examples/auto_agent.py")
    console.print("  [dim]$[/dim] forge inspect examples/auto_agent.forge")
    console.print()


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

@app.command()
def inspect(
    file:  Path = typer.Argument(..., help="Path to a .forge file"),
    flat:  bool = typer.Option(False, "--flat", help="Flat table instead of tree"),
):
    """Causal tree — all events, both layers."""
    label, events = _load(file)

    if flat:
        # fallback flat table
        t = Table(title=label, box=box.SIMPLE_HEAD, title_style="bold white")
        t.add_column("#",    style="dim", width=3, no_wrap=True)
        t.add_column("type",              width=14, no_wrap=True)
        t.add_column("summary")
        for i, e in enumerate(events):
            c = _STYLE.get(e.type, ("white",""))[0]
            t.add_row(str(i), f"[{c}]{e.type.value}[/{c}]", _summary(e))
        console.print(t)
    else:
        console.print()
        console.print(_build_tree(events, label))
        console.print()
        console.print(
            f"[dim]  {len(events)} events"
            f"  ({sum(1 for e in events if e.type in SEMANTIC_TYPES)} semantic /"
            f" {sum(1 for e in events if e.type not in SEMANTIC_TYPES)} technical)"
            f"  {file}[/dim]"
        )
        console.print()
        console.print(_legend())

    console.print()


@app.command()
def semantic(file: Path = typer.Argument(..., help="Path to a .forge file")):
    """Reasoning tree — semantic events only, technical stripped away."""
    label, events = _load(file)
    sem = semantic_trace(events)

    console.print()
    console.print(_build_tree(events, f"{label}  [dim](reasoning only)[/dim]",
                               show_types=SEMANTIC_TYPES))
    console.print()
    console.print(
        f"[dim]  {len(sem)} reasoning steps  "
        f"(of {len(events)} total)  {file}[/dim]"
    )
    console.print()


@app.command()
def cost(file: Path = typer.Argument(..., help="Path to a .forge file")):
    """Token usage and latency summary."""
    label, events = _load(file)
    s = cost_summary(events)

    llm_events  = [e for e in events if e.type == EventType.LLM_CALL]
    tool_events = [e for e in events if e.type == EventType.TOOL_CALL]

    # Per-call breakdown
    breakdown = Table(box=box.SIMPLE_HEAD, title="LLM calls", title_style="bold grey70",
                      show_header=True, header_style="dim")
    breakdown.add_column("#",        width=3,  style="dim")
    breakdown.add_column("model",    width=22)
    breakdown.add_column("prompt",   width=8,  justify="right")
    breakdown.add_column("compl.",   width=8,  justify="right")
    breakdown.add_column("latency",  width=10, justify="right")
    for i, e in enumerate(llm_events):
        p = e.payload
        breakdown.add_row(
            str(i),
            f"[grey70]{p.get('model','?')}[/grey70]",
            str(p.get("prompt_tokens",    0)),
            str(p.get("completion_tokens",0)),
            f"[dim]{p.get('latency_ms',0)}ms[/dim]",
        )

    # Summary panel
    total_tok = s.total_tokens
    summary   = Table(box=None, show_header=False, padding=(0, 2))
    summary.add_column(style="dim",   no_wrap=True)
    summary.add_column(style="bold",  no_wrap=True)
    summary.add_row("session",        f"[white]{label}[/white]")
    summary.add_row("LLM calls",      f"[cyan]{s.llm_calls}[/cyan]")
    summary.add_row("total tokens",   f"[cyan]{total_tok}[/cyan]  [dim]({s.prompt_tokens} prompt + {s.completion_tokens} compl.)[/dim]")
    summary.add_row("LLM latency",    f"[cyan]{s.llm_latency_ms}ms[/cyan]")
    summary.add_row("tool calls",     f"[grey70]{s.tool_calls}[/grey70]  [dim]{s.tool_latency_ms}ms[/dim]")
    if s.errors:
        summary.add_row("errors", f"[red]{s.errors}[/red]  [dim]({s.recoverable_errors} recoverable)[/dim]")
    else:
        summary.add_row("errors", "[green]0[/green]")

    console.print()
    console.print(Rule(f"[bold]forge cost[/bold]  [dim]{file.name}[/dim]", style="dim blue"))
    console.print()
    console.print(Columns([Panel(summary, border_style="dim blue"),
                            Panel(breakdown, border_style="dim blue")]))
    console.print()


@app.command("diff")
def diff_cmd(
    file_a: Path = typer.Argument(..., help="Baseline .forge file"),
    file_b: Path = typer.Argument(..., help="Comparison .forge file"),
):
    """Structural diff of two sessions — reasoning shape only."""
    label_a, events_a = _load(file_a)
    label_b, events_b = _load(file_b)
    result = diff(events_a, events_b)

    console.print()
    console.print(Rule("[bold]forge diff[/bold]", style="dim blue"))
    console.print(f"\n  [dim]baseline[/dim]    {label_a}")
    console.print(f"  [dim]comparison[/dim]  [bold]{label_b}[/bold]\n")

    for line in result.lines:
        colour, prefix = {
            "=": ("dim",   "  "),
            "+": ("green", "+ "),
            "-": ("red",   "- "),
        }[line.op.value]
        _, badge = _STYLE.get(line.type, ("white", "???"))
        console.print(f"  [{colour}]{prefix}[/{colour}]"
                      f"[{colour}]{badge}  {line.type.value}[/{colour}]")

    console.print()
    if result.is_identical():
        console.print("  [green]Structurally identical.[/green]\n")
    else:
        console.print(
            f"  [green]+{len(result.added)} added[/green]  "
            f"[red]-{len(result.removed)} removed[/red]  "
            f"[dim]={len(result.equal)} equal[/dim]\n"
        )

    # Cost delta table
    delta = Table(box=None, show_header=True, header_style="dim", padding=(0, 2))
    delta.add_column("",        width=12)
    delta.add_column("tokens",  justify="right", width=8)
    delta.add_column("latency", justify="right", width=10)
    delta.add_column("errors",  justify="right", width=7)
    delta.add_row("[dim]baseline[/dim]",
                  str(result.a_cost.total_tokens),
                  f"{result.a_cost.llm_latency_ms}ms",
                  str(result.a_cost.errors))
    delta.add_row("[bold]comparison[/bold]",
                  str(result.b_cost.total_tokens),
                  f"{result.b_cost.llm_latency_ms}ms",
                  str(result.b_cost.errors))
    tok_d   = result.b_cost.total_tokens   - result.a_cost.total_tokens
    lat_d   = result.b_cost.llm_latency_ms - result.a_cost.llm_latency_ms
    err_d   = result.b_cost.errors         - result.a_cost.errors
    def _sign(n: int, unit: str = "") -> str:
        if n > 0: return f"[red]+{n}{unit}[/red]"
        if n < 0: return f"[green]{n}{unit}[/green]"
        return "[dim]0[/dim]"
    delta.add_row("[dim]delta[/dim]", _sign(tok_d), _sign(lat_d, "ms"), _sign(err_d))
    console.print(Panel(delta, border_style="dim blue", title="[dim]cost[/dim]"))
    console.print()


@app.command()
def export(
    file:     Path = typer.Argument(..., help="Path to a .forge file"),
    out:      Path = typer.Option(None, "--out", help="Output path (default: <file>.html)"),
    no_open:  bool = typer.Option(False, "--no-open", help="Don't open browser automatically"),
):
    """Export session as a self-contained interactive HTML file."""
    from forge.export import render_html
    import webbrowser

    label, events = _load(file)
    html_str  = render_html(label, events)
    out_path  = out or file.with_suffix(".html")
    out_path.write_text(html_str, encoding="utf-8")

    console.print(f"[green]Exported:[/green] {out_path}  [dim]({len(html_str)//1024}KB)[/dim]")
    if not no_open:
        webbrowser.open(out_path.resolve().as_uri())


@app.command()
def analyze_cmd(
    file: Path = typer.Argument(..., help="Path to a .forge file"),
):
    """Detect reasoning failures — hallucinations, loops, unverified hypotheses."""
    from rich.padding import Padding

    label, events = _load(file)
    result = analyze(events)

    grade_colour = {"A": "green", "B": "green", "C": "yellow",
                    "D": "yellow", "F": "red"}.get(result.grade(), "white")
    score_colour = "green" if result.health_score >= 75 else \
                   "yellow" if result.health_score >= 40 else "red"

    console.print()
    console.print(Rule(f"[bold]forge analyze[/bold]  [dim]{file.name}[/dim]", style="dim blue"))
    console.print()

    # Score header
    score_text = Text()
    score_text.append(f"  {result.health_score}/100  ", style=f"bold {score_colour}")
    score_text.append(f"Grade: ", style="dim")
    score_text.append(result.grade(), style=f"bold {grade_colour}")
    score_text.append(f"   {result.total_events} events  "
                      f"{result.semantic_count} semantic  "
                      f"{result.total_tokens} tokens  "
                      f"{result.total_latency}ms", style="dim")
    console.print(score_text)
    console.print()

    if not result.findings:
        console.print("  [green]No reasoning failures detected. Reasoning looks healthy.[/green]")
    else:
        sev_colour = {Severity.CRITICAL: "red", Severity.WARNING: "yellow", Severity.INFO: "dim"}
        sev_icon   = {Severity.CRITICAL: "X", Severity.WARNING: "!", Severity.INFO: "i"}

        for f in result.findings:
            col  = sev_colour[f.severity]
            icon = sev_icon[f.severity]
            console.print(f"  [{col}][{icon}] {f.code.value}[/{col}]")
            console.print(f"      [bold]{f.title}[/bold]")
            console.print(f"      [dim]{f.detail}[/dim]")
            if f.suggestion:
                console.print(f"      [cyan]-> {f.suggestion}[/cyan]")
            console.print()

    if result.critical:
        console.print(f"  [red]{len(result.critical)} critical issue(s) found.[/red]  "
                      f"[dim]Fix these before trusting this agent's output.[/dim]")
    elif result.warnings:
        console.print(f"  [yellow]{len(result.warnings)} warning(s).[/yellow]  "
                      f"[dim]Review before deploying.[/dim]")
    else:
        console.print("  [green]All checks passed.[/green]")

    console.print()


app.command("analyze")(analyze_cmd)


if __name__ == "__main__":
    app()
