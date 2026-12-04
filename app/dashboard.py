"""Never Solve It Twice — results dashboard.

  streamlit run app/dashboard.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
RUNS = ROOT / "results" / "runs"

# Validated categorical slots (dataviz reference palette, light mode). Contrast WARN on light surface
# for orange/aqua -> every chart carries value labels and a table view.
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
MODE_COLOR = {"baseline": ORANGE, "meko": BLUE}
PATH_COLOR = {"reused": BLUE, "investigated": ORANGE, "escalated": AQUA}
TEXT2 = "#666666"

st.set_page_config(page_title="Never Solve It Twice", layout="wide")


def _guard_text(row) -> str:
    if row.get("guard_blocked"):
        return "vetoed (signal not found on this account)"
    ov = row.get("guard_overlap")
    if ov is None or pd.isna(ov):
        return "–" if row.get("path") != "reused" else "abstained (human-only signal)"
    return f"allowed ({ov:.0%} signal overlap)"


def run_files(prefix: str) -> list[Path]:
    fs = [f for f in RUNS.glob(f"{prefix}-*.jsonl") if not f.name.endswith(".events.jsonl")]
    return sorted(fs, key=lambda p: p.stat().st_mtime, reverse=True)


@st.cache_data
def load(path: str) -> pd.DataFrame:
    df = pd.read_json(path, lines=True)
    df["kind"] = df.occurrence.map(lambda o: "first-time" if o == 1 else "repeat")
    df["seq"] = range(1, len(df) + 1)
    df["cum_tokens"] = df.total_tokens.cumsum()
    if "solved_without_human" not in df:  # run files from before this metric existed
        df["solved_without_human"] = df.path.isin(["reused", "investigated"]) & df.agent_fix_correct
    return df


@st.cache_data
def load_events(path: str) -> dict:
    p = Path(path).with_suffix(".events.jsonl")
    if not p.exists():
        return {}
    return {e["ticket_id"]: e["events"] for e in map(json.loads, p.read_text(encoding="utf-8").splitlines())}


def layout(fig: go.Figure, title: str, ytitle: str) -> go.Figure:
    fig.update_layout(
        title=dict(text=title, font=dict(size=15)), height=360, margin=dict(l=10, r=10, t=50, b=10),
        plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)", bargap=0.35, bargroupgap=0.08,
        legend=dict(orientation="h", y=1.02, x=1, xanchor="right", yanchor="bottom"),
        hoverlabel=dict(bgcolor="white"),
    )
    fig.update_yaxes(title=ytitle, gridcolor="rgba(128,128,128,0.15)", zeroline=False, title_font_color=TEXT2)
    fig.update_xaxes(showgrid=False, title_font_color=TEXT2)
    return fig


st.title("Never Solve It Twice")
st.caption("Parcelly support desk · multi-agent memory on Meko · local LLM (Ollama) · synthetic data")

meko_files, base_files = run_files("meko"), run_files("baseline")
if not meko_files:
    st.warning("No runs yet. Run `python scripts/run.py --mode meko --auto-approve` first.")
    st.stop()

c1, c2 = st.columns(2)
mf = c1.selectbox("Meko run", meko_files, format_func=lambda p: p.name)
bf = c2.selectbox("Baseline run (no memory)", [None] + base_files, format_func=lambda p: p.name if p else "—",
                  index=1 if base_files else 0)
m = load(str(mf))
b = load(str(bf)) if bf else None

# ------------------------------------------------------------------ headline tiles
mr = m[m.kind == "repeat"]
tiles = st.columns(5)
if b is not None:
    br = b[b.kind == "repeat"]
    red = lambda a, c: f"{(1 - c / a):.0%}" if a else "–"
    tiles[0].metric("Tokens / repeat ticket", f"{mr.total_tokens.mean():,.0f}",
                    f"-{red(br.total_tokens.mean(), mr.total_tokens.mean())} vs baseline", delta_color="inverse")
    tiles[1].metric("LLM calls / repeat ticket", f"{mr.llm_calls.mean():.1f}",
                    f"-{red(br.llm_calls.mean(), mr.llm_calls.mean())} vs baseline", delta_color="inverse")
    tiles[2].metric("Human escalations (all)", int(m.human_touch.sum()),
                    f"{int(m.human_touch.sum() - b.human_touch.sum())} vs baseline", delta_color="inverse")
else:
    tiles[0].metric("Tokens / repeat ticket", f"{mr.total_tokens.mean():,.0f}")
    tiles[1].metric("LLM calls / repeat ticket", f"{mr.llm_calls.mean():.1f}")
    tiles[2].metric("Human escalations", int(m.human_touch.sum()))
tiles[3].metric("Repeats solved from memory", f"{(mr.path == 'reused').sum()} / {len(mr)}",
                help="the fix came from shared memory after verification against this customer's diagnostics")
tiles[4].metric("Cross-agent reuse", int(m.cross_agent_reuse.sum()),
                help="a fix learned by one resolver agent and reused by the other")

# ------------------------------------------------------------------ charts
left, right = st.columns(2)
with left:
    fig = go.Figure()
    frames = [("baseline", b), ("meko", m)] if b is not None else [("meko", m)]
    for name, df in frames:
        g = df.groupby("kind").total_tokens.mean().reindex(["first-time", "repeat"])
        fig.add_bar(x=g.index, y=g.values, name="Baseline (no memory)" if name == "baseline" else "Meko shared memory",
                    marker_color=MODE_COLOR[name], marker_line=dict(color="white", width=2),
                    text=[f"{v:,.0f}" for v in g.values], textposition="outside",
                    hovertemplate="%{x}: %{y:,.0f} tokens<extra>%{fullData.name}</extra>")
    st.plotly_chart(layout(fig, "Average tokens per ticket", "tokens"), width="stretch")

with right:
    fig = go.Figure()
    for name, df in frames:
        fig.add_scatter(x=df.seq, y=df.total_tokens, mode="lines+markers",
                        name="Baseline (no memory)" if name == "baseline" else "Meko shared memory",
                        line=dict(color=MODE_COLOR[name], width=2), marker=dict(size=8, line=dict(color="white", width=2)),
                        customdata=df[["ticket_id", "root_cause", "kind", "path"]],
                        hovertemplate="#%{x} %{customdata[0]} %{customdata[1]} (%{customdata[2]})<br>"
                                      "%{y:,} tokens · %{customdata[3]}<extra>%{fullData.name}</extra>")
    fig.update_layout(hovermode="x unified")
    st.plotly_chart(layout(fig, "Tokens per ticket, in arrival order", "tokens").update_xaxes(title="ticket #"),
                    width="stretch")

fig = go.Figure()
for name, df in frames:
    fig.add_scatter(x=df.seq, y=df.cum_tokens, mode="lines",
                    name="Baseline (no memory)" if name == "baseline" else "Meko shared memory",
                    line=dict(color=MODE_COLOR[name], width=3),
                    hovertemplate="after %{x} tickets: %{y:,} tokens<extra>%{fullData.name}</extra>")
    fig.add_annotation(x=df.seq.iloc[-1], y=df.cum_tokens.iloc[-1], text=f"{df.cum_tokens.iloc[-1]:,}",
                       showarrow=False, xanchor="left", xshift=6, font=dict(color=MODE_COLOR[name]))
fig.update_layout(hovermode="x unified")
st.plotly_chart(layout(fig, "Cumulative tokens: the gap widens as memory fills", "tokens").update_xaxes(
    title="tickets handled"), width="stretch")

left, right = st.columns(2)
with left:
    counts = m.groupby(["kind", "path"]).size().unstack(fill_value=0)
    fig = go.Figure()
    for p in ["reused", "investigated", "escalated"]:
        if p in counts:
            fig.add_bar(x=counts.index, y=counts[p], name=p, marker_color=PATH_COLOR[p],
                        marker_line=dict(color="white", width=2), text=counts[p], textposition="inside",
                        hovertemplate="%{x}: %{y} tickets<extra>" + p + "</extra>")
    fig.update_layout(barmode="stack")
    st.plotly_chart(layout(fig, "How tickets were resolved (Meko run)", "tickets"), width="stretch")
with right:
    cols = ["total_tokens", "llm_calls", "tool_steps", "wall_s", "agent_fix_correct", "solved_without_human",
            "human_touch"]
    rows = []
    for name, df in frames:
        for kind, g in df.groupby("kind"):
            r = g[cols].mean().round(2).to_dict()
            rows.append({"mode": name, "tickets": kind, "n": len(g), **r})
    st.markdown("**Summary table**")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("agent_fix_correct = the answer the agents produced (own diagnosis or a fix reused from memory) "
               "matched ground truth before any human wrote a fix. solved_without_human = closed by the agents "
               "with a correct fix. wall_s includes Meko network calls and trace logging.")

# ------------------------------------------------------------------ explain one decision
st.divider()
st.subheader("Explain a decision")
events = load_events(str(mf))
tid = st.selectbox("Ticket", m.ticket_id, format_func=lambda t: (
    f"{t} · {m.set_index('ticket_id').loc[t, 'root_cause']} · {m.set_index('ticket_id').loc[t, 'path']}"))
row = m.set_index("ticket_id").loc[tid]
a, bcol = st.columns([1, 2])
with a:
    st.markdown(f"**Path:** {row.path}  \n**Agent:** {row.agent}  \n**Tokens:** {row.total_tokens:,}  \n"
                f"**LLM calls / tool steps:** {row.llm_calls} / {row.tool_steps}  \n"
                f"**Runbook snippets in context:** {row.get('runbook_hits', '–')}  \n"
                f"**Reused memory from:** {row.memory_hit_author or '–'}"
                f"{' (ticket ' + str(row.get('reuse_source_ticket')) + ')' if row.get('reuse_source_ticket') else ''}  \n"
                f"**Reuse guard:** {_guard_text(row)}  \n"
                f"**Meko conversation (trace):** `{row.conversation_id}`")
    st.markdown(f"**Root cause:** {row.root_cause_text}\n\n**Fix:** {row.fix_text}")
with bcol:
    for ev in events.get(tid, []):
        kind = ev.get("kind")
        with st.expander(f"{ev.get('t', 0):>5}s · {kind}", expanded=kind in ("triage", "apply_known", "human_fix")):
            if kind == "triage":
                st.write(f"Category **{ev['category']}** · matched memory `{ev.get('matched_memory_id')}` "
                         f"(confidence {ev.get('match_confidence')})")
                st.caption(ev.get("reasoning", ""))
            elif kind in ("investigate", "apply_known"):
                for c in ev.get("calls", []):
                    st.code(f"{c['tool']}({c['args']})\n→ {c['result']}", language="text")
                if kind == "apply_known":
                    st.write(f"Same root cause as ticket {ev.get('source_ticket')}: **{ev.get('same_root_cause')}**. "
                             f"Evidence: {ev.get('evidence')}")
                    if ev.get("guard_overlap") is not None:
                        st.caption(f"Guard: {ev['guard_overlap']:.0%} of the remembered signal found in this "
                                   f"account's diagnostics → {'allowed' if ev.get('guard_allowed') else 'vetoed'}")
                else:
                    st.json(ev.get("proposal", {}), expanded=False)
            else:
                st.json({k: v for k, v in ev.items() if k not in ("t", "kind")}, expanded=True)
