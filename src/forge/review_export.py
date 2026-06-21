"""
Forge Review HTML — android-ai specific report renderer.

render_review_html(session_label, events, source_code, filename) -> str

Features:
- Big verdict banner
- SVG reasoning flow diagram
- Syntax-highlighted source with annotated problem lines
- Evidence cards
- Recommendation
- Collapsible reasoning chain
- 100% self-contained, no CDN
"""

from __future__ import annotations

import html
import json
import re
from uuid import UUID

from forge.model import Event, EventType


# ---------------------------------------------------------------------------
# Colour palette
# ---------------------------------------------------------------------------

_COL = {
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

_LAB = {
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
# Extract structured data from events
# ---------------------------------------------------------------------------

def _extract(events: list[Event]) -> dict:
    out = {
        "hypothesis":     "",
        "evidence":       [],
        "verdict":        "needs-work",
        "recommendation": "",
        "details":        "",
        "tokens":         0,
        "latency_ms":     0,
        "model":          "unknown",
        "filename":       "",
    }
    for e in events:
        p = e.payload
        if e.type == EventType.OBSERVATION:
            content = str(p.get("content", ""))
            m = re.search(r"File:\s*(\S+)", content)
            if m:
                out["filename"] = m.group(1)
        elif e.type == EventType.HYPOTHESIS:
            out["hypothesis"] = str(p.get("claim", ""))
        elif e.type == EventType.EVIDENCE:
            out["evidence"].append(str(p.get("query", "")))
        elif e.type == EventType.VERIFICATION:
            out["verdict"]        = str(p.get("outcome", "needs-work"))
            out["recommendation"] = str(p.get("conclusion", ""))
        elif e.type == EventType.DECISION:
            out["recommendation"] = str(p.get("action", ""))
            out["details"]        = str(p.get("rationale", ""))
        elif e.type == EventType.LLM_CALL:
            out["tokens"]    += p.get("prompt_tokens", 0) + p.get("completion_tokens", 0)
            out["latency_ms"] += p.get("latency_ms", 0)
            out["model"]      = str(p.get("model", out["model"]))
    return out


# ---------------------------------------------------------------------------
# SVG reasoning flow diagram
# ---------------------------------------------------------------------------

def _build_diagram(events: list[Event]) -> str:
    """Render the causal DAG as an inline SVG flow diagram."""
    by_id:    dict[UUID, Event]              = {e.id: e for e in events}
    children: dict[UUID | None, list[Event]] = {}
    for e in events:
        children.setdefault(e.parent_id, []).append(e)

    # Layout constants
    NODE_W, NODE_H = 180, 44
    H_GAP, V_GAP   = 24, 36
    PAD             = 20

    # Assign (col, row) to each node via BFS
    positions: dict[UUID, tuple[int,int]] = {}
    col_cursors: dict[int, int] = {}   # row -> next available col

    def layout(event_id: UUID | None, row: int, col_hint: int) -> int:
        """Returns the col used by this node."""
        kids = children.get(event_id, [])
        if event_id is None:
            # virtual root — just lay out children
            col = col_hint
            for kid in kids:
                col = layout(kid.id, row, col)
            return col

        event = by_id[event_id]
        if not kids:
            c = col_hint
            positions[event_id] = (c, row)
            return c + 1
        else:
            start_col = col_hint
            col = col_hint
            for kid in kids:
                col = layout(kid.id, row + 1, col)
            end_col = col
            # centre parent over children
            mid = (start_col + end_col - 1) / 2
            positions[event_id] = (mid, row)
            return end_col

    layout(None, 0, 0)

    if not positions:
        return ""

    max_col = max(c for c, r in positions.values())
    max_row = max(r for c, r in positions.values())

    total_w = int((max_col + 1) * (NODE_W + H_GAP) + PAD * 2)
    total_h = int((max_row + 1) * (NODE_H + V_GAP) + PAD * 2)

    def cx(col: float) -> float:
        return PAD + col * (NODE_W + H_GAP) + NODE_W / 2

    def cy(row: float) -> float:
        return PAD + row * (NODE_H + V_GAP) + NODE_H / 2

    def node_x(col: float) -> float:
        return PAD + col * (NODE_W + H_GAP)

    def node_y(row: float) -> float:
        return PAD + row * (NODE_H + V_GAP)

    arrows = []
    nodes  = []

    for eid, (col, row) in positions.items():
        event = by_id[eid]
        kids  = [by_id[k.id] for k in children.get(eid, []) if k.id in positions]
        for kid in kids:
            kc, kr = positions[kid.id]
            x1, y1 = cx(col), cy(row) + NODE_H / 2
            x2, y2 = cx(kc),  cy(kr) - NODE_H / 2
            mid_y  = (y1 + y2) / 2
            colour = _COL.get(event.type, "#555")
            arrows.append(
                f'<path d="M{x1:.1f},{y1:.1f} C{x1:.1f},{mid_y:.1f} {x2:.1f},{mid_y:.1f} {x2:.1f},{y2:.1f}" '
                f'stroke="{colour}" stroke-width="1.5" fill="none" stroke-opacity=".5"/>'
                f'<polygon points="{x2:.1f},{y2:.1f} {x2-4:.1f},{y2-8:.1f} {x2+4:.1f},{y2-8:.1f}" '
                f'fill="{colour}" opacity=".5"/>'
            )

    for eid, (col, row) in positions.items():
        event  = by_id[eid]
        colour = _COL.get(event.type, "#888")
        label  = _LAB.get(event.type, event.type.value)
        p      = event.payload

        # Short content line
        if event.type == EventType.HYPOTHESIS:
            detail = str(p.get("claim", ""))[:28]
        elif event.type == EventType.EVIDENCE:
            detail = str(p.get("query", ""))[:28]
        elif event.type == EventType.VERIFICATION:
            detail = str(p.get("outcome", ""))[:28]
        elif event.type == EventType.DECISION:
            detail = str(p.get("action", ""))[:28]
        elif event.type == EventType.LLM_CALL:
            tok    = p.get("prompt_tokens", 0) + p.get("completion_tokens", 0)
            detail = f'{tok} tok  {p.get("latency_ms",0)}ms'
        elif event.type == EventType.OBSERVATION:
            detail = "input received"
        else:
            detail = ""

        nx, ny  = node_x(col), node_y(row)
        detail_e = html.escape(detail + "..." if len(detail) >= 28 else detail)
        label_e  = html.escape(label)

        nodes.append(f"""
<g>
  <rect x="{nx:.1f}" y="{ny:.1f}" width="{NODE_W}" height="{NODE_H}"
    rx="8" ry="8"
    fill="#161b22" stroke="{colour}" stroke-width="1.5"/>
  <text x="{nx+10:.1f}" y="{ny+16:.1f}"
    font-family="Segoe UI,system-ui,sans-serif" font-size="10"
    font-weight="700" fill="{colour}" text-anchor="start">{label_e}</text>
  <text x="{nx+10:.1f}" y="{ny+30:.1f}"
    font-family="Segoe UI,system-ui,sans-serif" font-size="10"
    fill="#8b949e" text-anchor="start">{detail_e}</text>
</g>""")

    svg_content = "\n".join(arrows) + "\n".join(nodes)
    return f"""<svg viewBox="0 0 {total_w} {total_h}" width="{total_w}" height="{total_h}"
  xmlns="http://www.w3.org/2000/svg" style="max-width:100%;display:block;">
  <defs>
    <style>text {{ dominant-baseline: middle; }}</style>
  </defs>
  {svg_content}
</svg>"""


# ---------------------------------------------------------------------------
# Syntax-highlighted source
# ---------------------------------------------------------------------------

def _highlight(source: str, filename: str) -> tuple[str, str]:
    try:
        from pygments import highlight
        from pygments.lexers import get_lexer_for_filename, TextLexer
        from pygments.formatters import HtmlFormatter
        try:
            lexer = get_lexer_for_filename(filename)
        except Exception:
            lexer = TextLexer()
        fmt  = HtmlFormatter(style="github-dark", linenos=True,
                             linenostart=1, linespans="codeline",
                             cssclass="source", wrapcode=True)
        return highlight(source, lexer, fmt), HtmlFormatter(style="github-dark").get_style_defs(".source")
    except Exception:
        esc   = html.escape(source)
        lines = esc.splitlines()
        body  = "\n".join(
            f'<span id="codeline-{i+1}" class="line">'
            f'<span class="ln">{str(i+1).rjust(4)}</span>  {l}</span>'
            for i, l in enumerate(lines)
        )
        return f'<pre class="source plain">{body}</pre>', ""


# ---------------------------------------------------------------------------
# Verdict
# ---------------------------------------------------------------------------

def _verdict(v: str) -> tuple[str, str, str]:
    vl = v.lower()
    if "critical" in vl or "fail" in vl:
        return "CRITICAL ISSUE", "#f87171", "🔴"
    if "good" in vl or "confirmed" in vl or "approve" in vl:
        return "LOOKS GOOD", "#4ade80", "✅"
    return "NEEDS WORK", "#fbbf24", "⚠️"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def render_review_html(
    session_label: str,
    events:        list[Event],
    source_code:   str = "",
    filename:      str = "file",
) -> str:
    data          = _extract(events)
    fname         = data["filename"] or filename
    vtext, vcol, vicon = _verdict(data["verdict"])
    code_html, pyg_css = _highlight(source_code, fname) if source_code else ("", "")
    diagram_svg   = _build_diagram(events)

    ev_items = "".join(
        f'<div class="ev-card"><span class="ev-plus">+</span>{html.escape(e)}</div>'
        for e in data["evidence"] if e.strip()
    )

    reasoning_rows = ""
    for e in events:
        col = _COL.get(e.type, "#888")
        lbl = _LAB.get(e.type, e.type.value)
        p   = e.payload
        if e.type == EventType.HYPOTHESIS:    s = str(p.get("claim",""))[:100]
        elif e.type == EventType.EVIDENCE:    s = str(p.get("query",""))[:100]
        elif e.type == EventType.VERIFICATION:s = f'{p.get("outcome","?")} — {str(p.get("conclusion",""))[:80]}'
        elif e.type == EventType.DECISION:    s = str(p.get("action",""))[:100]
        elif e.type == EventType.LLM_CALL:
            tok = p.get("prompt_tokens",0)+p.get("completion_tokens",0)
            s   = f'{p.get("model","?")}  {tok} tok  {p.get("latency_ms",0)}ms'
        elif e.type == EventType.OBSERVATION: s = f"analysing {fname}"
        else: s = ""
        pj = html.escape(json.dumps(p, indent=2, default=str))
        reasoning_rows += f"""
<div class="r-row">
  <span class="r-badge" style="color:{col};border-color:{col}">{html.escape(lbl)}</span>
  <span class="r-text">{html.escape(s)}</span>
  <details class="r-payload"><summary>json</summary><pre>{pj}</pre></details>
</div>"""

    t     = html.escape(session_label)
    rec   = html.escape(data["recommendation"])
    det   = html.escape(data["details"])
    hyp   = html.escape(data["hypothesis"])
    model = html.escape(data["model"])

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Forge: {html.escape(fname)}</title>
<style>
*,*::before,*::after{{box-sizing:border-box;margin:0;padding:0}}
body{{background:#0d1117;color:#e6edf3;font-family:'Segoe UI',system-ui,sans-serif;font-size:14px;line-height:1.6}}

/* Header */
.header{{background:#161b22;border-bottom:1px solid #30363d;padding:18px 28px;display:flex;align-items:center;gap:20px;flex-wrap:wrap}}
.wordmark{{font-size:10px;font-weight:800;letter-spacing:4px;color:#388bfd;text-transform:uppercase;margin-bottom:4px}}
.header h1{{font-size:17px;font-weight:600;color:#f0f6fc}}
.header-meta{{font-size:11px;color:#6e7681;margin-top:3px}}
.verdict{{display:inline-flex;align-items:center;gap:8px;padding:8px 18px;border-radius:8px;border:2px solid;font-weight:800;font-size:13px;letter-spacing:1.5px;background:rgba(0,0,0,.4);margin-left:auto;white-space:nowrap}}

/* Layout */
.body{{display:grid;grid-template-columns:1fr 400px;min-height:calc(100vh - 72px)}}
@media(max-width:960px){{.body{{grid-template-columns:1fr}}}}

/* Left: diagram + code */
.left-pane{{border-right:1px solid #21262d;overflow:hidden;display:flex;flex-direction:column}}
.pane-title{{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.7px;color:#6e7681;padding:10px 20px;border-bottom:1px solid #21262d;background:#161b22}}
.diagram-wrap{{padding:20px;overflow-x:auto;background:#0d1117;border-bottom:1px solid #21262d}}
.code-wrap{{overflow:auto;flex:1}}

/* Pygments */
{pyg_css}
.source{{font-size:12.5px;font-family:'Cascadia Code','Fira Code',monospace}}
pre{{margin:0}}
.source.plain{{padding:16px 20px;color:#c9d1d9;line-height:1.7}}
.source.plain .line{{display:block}}
.source.plain .ln{{color:#484f58;user-select:none;margin-right:16px}}

/* Right: review panel */
.right-pane{{padding:20px;display:flex;flex-direction:column;gap:16px;overflow-y:auto}}

.card{{background:#161b22;border:1px solid #21262d;border-radius:8px;overflow:hidden}}
.card-title{{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.7px;color:#6e7681;padding:9px 14px;border-bottom:1px solid #21262d;background:#161b22}}
.card-body{{padding:14px}}

.hyp-text{{font-size:14px;color:#fbbf24;line-height:1.6}}

.ev-card{{background:#0d1117;border-left:3px solid #60a5fa;border-radius:0 6px 6px 0;padding:8px 12px;margin-bottom:8px;font-size:13px;color:#c9d1d9;line-height:1.5}}
.ev-card:last-child{{margin-bottom:0}}
.ev-plus{{color:#4ade80;font-weight:700;margin-right:8px}}

.rec-text{{font-size:14px;color:#c084fc;line-height:1.6;margin-bottom:8px}}
.det-text{{font-size:13px;color:#8b949e;line-height:1.6}}

/* Stats row */
.stats-row{{display:flex;gap:20px;flex-wrap:wrap}}
.stat{{display:flex;flex-direction:column}}
.stat-val{{font-size:18px;font-weight:700;color:#f0f6fc}}
.stat-lbl{{font-size:10px;color:#6e7681;text-transform:uppercase;letter-spacing:.5px}}

/* Reasoning chain */
.chain-toggle{{width:100%;background:none;border:none;cursor:pointer;text-align:left;padding:9px 14px;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.7px;color:#6e7681;display:flex;align-items:center;gap:6px}}
.chain-toggle:hover{{color:#c9d1d9}}
.r-chain{{padding:10px 12px;display:flex;flex-direction:column;gap:6px}}
.r-row{{display:flex;align-items:flex-start;gap:8px;padding:6px 8px;border-radius:6px;background:#0d1117}}
.r-badge{{font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.4px;border:1px solid;border-radius:4px;padding:1px 6px;white-space:nowrap;flex-shrink:0;margin-top:2px}}
.r-text{{font-size:12px;color:#8b949e;flex:1;line-height:1.5}}
.r-payload{{font-size:10px}}
.r-payload summary{{cursor:pointer;color:#388bfd;font-size:10px}}
.r-payload pre{{font-size:10px;color:#6e7681;white-space:pre-wrap;word-break:break-all;margin-top:4px;max-height:100px;overflow-y:auto}}
</style>
</head>
<body>

<div class="header">
  <div>
    <div class="wordmark">Forge</div>
    <h1>{t}</h1>
    <div class="header-meta">{model} &nbsp;·&nbsp; {data['tokens']} tokens &nbsp;·&nbsp; {data['latency_ms']}ms</div>
  </div>
  <div class="verdict" style="color:{vcol};border-color:{vcol}">{vicon} {vtext}</div>
</div>

<div class="body">

  <div class="left-pane">
    <div class="pane-title">Reasoning flow</div>
    <div class="diagram-wrap">
      {diagram_svg if diagram_svg else '<p style="color:#6e7681;font-size:12px">No events to diagram.</p>'}
    </div>
    {'<div class="pane-title">Source: ' + html.escape(fname) + '</div><div class="code-wrap">' + code_html + '</div>' if source_code else ''}
  </div>

  <div class="right-pane">

    <div class="card">
      <div class="card-title">Hypothesis</div>
      <div class="card-body"><div class="hyp-text">{hyp}</div></div>
    </div>

    <div class="card">
      <div class="card-title">Evidence</div>
      <div class="card-body">
        {ev_items or '<div style="color:#6e7681;font-size:13px">No explicit evidence recorded.</div>'}
      </div>
    </div>

    <div class="card">
      <div class="card-title">Recommendation</div>
      <div class="card-body">
        <div class="rec-text">{rec}</div>
        {f'<div class="det-text">{det}</div>' if det else ''}
      </div>
    </div>

    <div class="card">
      <div class="card-title">Session stats</div>
      <div class="card-body">
        <div class="stats-row">
          <div class="stat"><span class="stat-val">{len(events)}</span><span class="stat-lbl">events</span></div>
          <div class="stat"><span class="stat-val" style="color:#60a5fa">{data['tokens']}</span><span class="stat-lbl">tokens</span></div>
          <div class="stat"><span class="stat-val" style="color:#fbbf24">{data['latency_ms']}ms</span><span class="stat-lbl">latency</span></div>
        </div>
      </div>
    </div>

    <div class="card">
      <details>
        <summary class="chain-toggle">&#9654; Full reasoning chain ({len(events)} events)</summary>
        <div class="r-chain">{reasoning_rows}</div>
      </details>
    </div>

  </div>
</div>

</body>
</html>"""
