"""
Forge HTML export — RFC-0006 companion.

render_html(label, events) -> str

Returns a fully self-contained HTML file (inline CSS + JS) that visualises
a Forge session as an interactive causal tree.  No external dependencies,
no server required — open the file in any browser.
"""

from __future__ import annotations

import html
import json
from uuid import UUID

from forge.model import Event, EventType, SEMANTIC_TYPES


# ---------------------------------------------------------------------------
# Colour palette — mirrors cli.py exactly
# ---------------------------------------------------------------------------

_COLOUR: dict[EventType, str] = {
    EventType.OBSERVATION:  "#22d3ee",
    EventType.HYPOTHESIS:   "#fbbf24",
    EventType.EVIDENCE:     "#60a5fa",
    EventType.VERIFICATION: "#4ade80",
    EventType.DECISION:     "#c084fc",
    EventType.FEEDBACK:     "#86efac",
    EventType.LLM_CALL:     "#6b7280",
    EventType.TOOL_CALL:    "#4b5563",
    EventType.ERROR:        "#f87171",
}

_LABEL: dict[EventType, str] = {
    EventType.OBSERVATION:  "observed",
    EventType.HYPOTHESIS:   "hypothesis",
    EventType.EVIDENCE:     "evidence",
    EventType.VERIFICATION: "verified",
    EventType.DECISION:     "decided",
    EventType.FEEDBACK:     "feedback",
    EventType.LLM_CALL:     "llm call",
    EventType.TOOL_CALL:    "tool call",
    EventType.ERROR:        "error",
}


# ---------------------------------------------------------------------------
# Payload summary (mirrors cli.py _summary())
# ---------------------------------------------------------------------------

def _summary(event: Event) -> str:
    p = event.payload
    if event.type == EventType.OBSERVATION:
        content = str(p.get("content", "")).replace("\n", " ")
        return f'<span class="dim">src=</span>{html.escape(str(p.get("source","?")))}  {html.escape(content[:80])}'
    if event.type == EventType.HYPOTHESIS:
        conf = f'  <span class="dim">conf=</span>{p["confidence"]}' if "confidence" in p else ""
        return html.escape(str(p.get("claim", ""))[:90]) + conf
    if event.type == EventType.EVIDENCE:
        sup  = '<span class="sup-yes">[+]</span>' if p.get("supports") else '<span class="sup-no">[-]</span>'
        return f'{sup} {html.escape(str(p.get("query",""))[:80])}'
    if event.type == EventType.VERIFICATION:
        out  = str(p.get("outcome", "?"))
        cls  = "confirmed" if out == "confirmed" else "inconclusive"
        conc = html.escape(str(p.get("conclusion", ""))[:70].replace("\n", " "))
        return f'<span class="{cls}">{html.escape(out)}</span>  {conc}'
    if event.type == EventType.DECISION:
        return html.escape(str(p.get("action", ""))[:90])
    if event.type == EventType.FEEDBACK:
        rating = str(p.get("rating", "?"))
        cls    = "confirmed" if rating == "positive" else "error-text" if rating == "negative" else "dim"
        return f'<span class="{cls}">{html.escape(rating)}</span>  {html.escape(str(p.get("comment",""))[:70])}'
    if event.type == EventType.LLM_CALL:
        tok = p.get("prompt_tokens", 0) + p.get("completion_tokens", 0)
        return (f'<span class="dim">{html.escape(str(p.get("model","?")))}</span>'
                f'  {tok} tokens  <span class="dim">{p.get("latency_ms",0)}ms</span>')
    if event.type == EventType.TOOL_CALL:
        ok  = '<span class="confirmed">ok</span>' if p.get("success") else '<span class="error-text">FAILED</span>'
        arg = str(list(p.get("arguments", {}).values())[:1])[1:-1].strip("'\"")[:25]
        return (f'<span class="dim">{html.escape(str(p.get("tool","?")))}</span>'
                f'({html.escape(arg)})  {ok}  <span class="dim">{p.get("latency_ms",0)}ms</span>')
    if event.type == EventType.ERROR:
        rec = '<span class="inconclusive">recoverable</span>' if p.get("recoverable") else '<span class="error-text">fatal</span>'
        return f'{html.escape(str(p.get("error_type","?")))}  {html.escape(str(p.get("message",""))[:50])}  {rec}'
    return html.escape(str(p)[:80])


# ---------------------------------------------------------------------------
# Tree renderer
# ---------------------------------------------------------------------------

def _render_tree(events: list[Event]) -> str:
    by_id:    dict[UUID, Event]             = {e.id: e for e in events}
    children: dict[UUID | None, list[Event]] = {}
    for e in events:
        children.setdefault(e.parent_id, []).append(e)

    def render_node(event: Event, depth: int) -> str:
        colour  = _COLOUR.get(event.type, "#ffffff")
        label   = _LABEL.get(event.type, event.type.value)
        summary = _summary(event)
        payload = html.escape(json.dumps(event.payload, indent=2, default=str))
        is_sem  = event.type in SEMANTIC_TYPES
        layer   = "sem" if is_sem else "tec"

        kids = "".join(render_node(c, depth + 1) for c in children.get(event.id, []))
        kids_html = f'<div class="children">{kids}</div>' if kids else ""

        return f"""
<details class="node node-{layer}" open>
  <summary class="node-summary" style="border-left-color:{colour}">
    <span class="badge" style="color:{colour}">{html.escape(label)}</span>
    <span class="node-text">{summary}</span>
    <span class="ts dim">{event.timestamp.strftime("%H:%M:%S")}</span>
  </summary>
  <div class="payload"><pre>{payload}</pre></div>
  {kids_html}
</details>"""

    roots = children.get(None, [])
    return "".join(render_node(r, 0) for r in roots)


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

def _stats(events: list[Event]) -> dict:
    llm_events  = [e for e in events if e.type == EventType.LLM_CALL]
    total_tok   = sum(e.payload.get("prompt_tokens", 0) + e.payload.get("completion_tokens", 0)
                      for e in llm_events)
    total_lat   = sum(e.payload.get("latency_ms", 0) for e in llm_events)
    errors      = sum(1 for e in events if e.type == EventType.ERROR)
    sem_count   = sum(1 for e in events if e.type in SEMANTIC_TYPES)
    return {
        "total":    len(events),
        "semantic": sem_count,
        "technical": len(events) - sem_count,
        "tokens":   total_tok,
        "latency":  total_lat,
        "llm_calls": len(llm_events),
        "errors":   errors,
        "llm_events": llm_events,
    }


def _token_bars(llm_events: list[Event]) -> str:
    if not llm_events:
        return ""
    max_tok = max(
        e.payload.get("prompt_tokens", 0) + e.payload.get("completion_tokens", 0)
        for e in llm_events
    ) or 1

    rows = ""
    for i, e in enumerate(llm_events):
        p     = e.payload
        pt    = p.get("prompt_tokens", 0)
        ct    = p.get("completion_tokens", 0)
        total = pt + ct
        pw    = int(pt / max_tok * 200)
        cw    = int(ct / max_tok * 200)
        rows += f"""
<div class="bar-row">
  <span class="bar-label dim">call {i}</span>
  <div class="bars">
    <div class="bar bar-prompt" style="width:{pw}px" title="prompt: {pt}"></div>
    <div class="bar bar-compl"  style="width:{cw}px" title="completion: {ct}"></div>
  </div>
  <span class="bar-num dim">{total} tok  {p.get('latency_ms',0)}ms</span>
</div>"""
    return f'<div class="token-chart"><h3>LLM calls</h3>{rows}</div>'


# ---------------------------------------------------------------------------
# Full HTML
# ---------------------------------------------------------------------------

_CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  background: #0d1117;
  color: #e6edf3;
  font-family: 'Segoe UI', system-ui, sans-serif;
  font-size: 14px;
  line-height: 1.6;
}
a { color: #58a6ff; }

/* Header */
.header {
  background: #161b22;
  border-bottom: 1px solid #30363d;
  padding: 20px 32px;
}
.header h1 {
  font-size: 20px;
  font-weight: 600;
  color: #f0f6fc;
  margin-bottom: 12px;
}
.forge-badge {
  background: #1f6feb;
  color: #fff;
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 4px;
  margin-right: 10px;
  letter-spacing: 1px;
}
.stats {
  display: flex;
  gap: 24px;
  flex-wrap: wrap;
  margin-top: 10px;
}
.stat { display: flex; flex-direction: column; }
.stat-value { font-size: 22px; font-weight: 600; color: #f0f6fc; }
.stat-label { font-size: 11px; color: #8b949e; text-transform: uppercase; letter-spacing: .5px; }

/* Controls */
.controls {
  padding: 12px 32px;
  background: #161b22;
  border-bottom: 1px solid #30363d;
  display: flex;
  gap: 8px;
}
button {
  background: #21262d;
  color: #c9d1d9;
  border: 1px solid #30363d;
  padding: 4px 12px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 12px;
}
button:hover { background: #30363d; }

/* Layout */
.main { display: flex; gap: 0; }
.tree-pane {
  flex: 1;
  padding: 24px 32px;
  overflow-x: auto;
}
.side-pane {
  width: 280px;
  min-width: 280px;
  padding: 24px 20px;
  border-left: 1px solid #30363d;
  background: #161b22;
}

/* Tree nodes */
details.node { margin: 4px 0 4px 20px; }
details.node > summary { list-style: none; }
details.node > summary::-webkit-details-marker { display: none; }

.node-summary {
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 6px 10px;
  border-left: 3px solid #30363d;
  border-radius: 0 6px 6px 0;
  cursor: pointer;
  transition: background .1s;
  flex-wrap: wrap;
}
.node-summary:hover { background: #161b22; }

.badge {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: .5px;
  min-width: 80px;
}
.node-text { flex: 1; color: #c9d1d9; }
.ts { font-size: 11px; margin-left: auto; }

.payload {
  margin: 4px 0 4px 20px;
  background: #161b22;
  border: 1px solid #21262d;
  border-radius: 6px;
  padding: 10px 14px;
  display: none;
}
details[open] > .payload { display: block; }
.payload pre {
  font-family: 'Cascadia Code', 'Fira Code', monospace;
  font-size: 12px;
  color: #8b949e;
  white-space: pre-wrap;
  word-break: break-all;
}

.children { margin-left: 12px; border-left: 1px dashed #21262d; padding-left: 4px; }

/* Utility */
.dim { color: #6e7681; }
.confirmed { color: #4ade80; }
.inconclusive { color: #fbbf24; }
.error-text { color: #f87171; }
.sup-yes { color: #4ade80; font-weight: 700; }
.sup-no  { color: #f87171; font-weight: 700; }

/* Token chart */
.token-chart { margin-top: 8px; }
.token-chart h3 { font-size: 12px; color: #8b949e; text-transform: uppercase; margin-bottom: 12px; letter-spacing: .5px; }
.bar-row { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.bar-label { min-width: 36px; font-size: 11px; }
.bars { display: flex; gap: 2px; }
.bar { height: 14px; border-radius: 2px; min-width: 2px; }
.bar-prompt { background: #1f6feb; }
.bar-compl  { background: #388bfd; opacity: .7; }
.bar-num { font-size: 11px; }

/* Legend */
.legend { margin-top: 24px; }
.legend h3 { font-size: 12px; color: #8b949e; text-transform: uppercase; margin-bottom: 10px; letter-spacing: .5px; }
.legend-item { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; font-size: 12px; }
.legend-dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }
"""

_JS = """
function expandAll() {
  document.querySelectorAll('details.node').forEach(d => d.open = true);
}
function collapseAll() {
  document.querySelectorAll('details.node').forEach(d => d.open = false);
}
"""


def render_html(label: str, events: list[Event]) -> str:
    s       = _stats(events)
    tree    = _render_tree(events)
    bars    = _token_bars(s["llm_events"])

    legend_items = "".join(
        f'<div class="legend-item">'
        f'<div class="legend-dot" style="background:{c}"></div>'
        f'<span>{_LABEL[t]}</span></div>'
        for t, c in _COLOUR.items()
    )

    errors_html = (f'<div class="stat"><span class="stat-value" style="color:#f87171">{s["errors"]}</span>'
                   f'<span class="stat-label">errors</span></div>') if s["errors"] else ""

    title = html.escape(label)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Forge: {title}</title>
<style>{_CSS}</style>
</head>
<body>

<div class="header">
  <h1><span class="forge-badge">FORGE</span>{title}</h1>
  <div class="stats">
    <div class="stat">
      <span class="stat-value">{s['total']}</span>
      <span class="stat-label">events</span>
    </div>
    <div class="stat">
      <span class="stat-value" style="color:#22d3ee">{s['semantic']}</span>
      <span class="stat-label">semantic</span>
    </div>
    <div class="stat">
      <span class="stat-value" style="color:#6b7280">{s['technical']}</span>
      <span class="stat-label">technical</span>
    </div>
    <div class="stat">
      <span class="stat-value" style="color:#60a5fa">{s['tokens']}</span>
      <span class="stat-label">tokens</span>
    </div>
    <div class="stat">
      <span class="stat-value" style="color:#fbbf24">{s['latency']}ms</span>
      <span class="stat-label">llm latency</span>
    </div>
    {errors_html}
  </div>
</div>

<div class="controls">
  <button onclick="expandAll()">Expand all</button>
  <button onclick="collapseAll()">Collapse all</button>
</div>

<div class="main">
  <div class="tree-pane">
    {tree if tree else '<p class="dim">No events in this session.</p>'}
  </div>
  <div class="side-pane">
    {bars}
    <div class="legend">
      <h3>Event types</h3>
      {legend_items}
    </div>
  </div>
</div>

<script>{_JS}</script>
</body>
</html>"""
