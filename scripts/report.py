"""Build the results report from run files.

  python scripts/report.py --meko results/runs/meko-xxx.jsonl --baseline results/runs/baseline-yyy.jsonl
  (defaults to the newest file of each mode)

Writes results/RESULTS.md and results/summary.json.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import typer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from nst.config import RESULTS  # noqa: E402

app = typer.Typer(add_completion=False)

COLS = ["tickets", "avg_tokens", "avg_llm_calls", "avg_tool_steps", "avg_llm_seconds", "avg_seconds",
        "agent_correct", "solved_without_human", "human_escalations", "reused", "avg_runbook_hits"]


def newest(prefix: str) -> Path | None:
    files = sorted((RESULTS / "runs").glob(f"{prefix}-*.jsonl"), key=lambda p: p.stat().st_mtime)
    files = [f for f in files if not f.name.endswith(".events.jsonl") and "smoke" not in f.name]
    return files[-1] if files else None


def load(p: Path) -> pd.DataFrame:
    df = pd.read_json(p, lines=True)
    df["kind"] = df.occurrence.map(lambda o: "first-time" if o == 1 else "repeat")
    # older run files predate these columns
    if "solved_without_human" not in df:
        df["solved_without_human"] = df.path.isin(["reused", "investigated"]) & df.agent_fix_correct
    if "reused_human_fix" not in df:
        df["reused_human_fix"] = (df.path == "reused") & (df.memory_hit_author == "human-tier2")
    return df


def agg(df: pd.DataFrame) -> dict:
    out = {
        "tickets": int(len(df)),
        "avg_tokens": round(df.total_tokens.mean(), 0),
        "total_tokens": int(df.total_tokens.sum()),
        "avg_llm_calls": round(df.llm_calls.mean(), 2),
        "avg_tool_steps": round(df.tool_steps.mean(), 2),
        "avg_seconds": round(df.wall_s.mean(), 2),
        "avg_llm_seconds": round(df.llm_s.mean(), 2),
        "agent_correct": round(df.agent_fix_correct.mean(), 3),
        "solved_without_human": round(df.solved_without_human.mean(), 3),
        "human_escalations": int(df.human_touch.sum()),
        "reused": int((df.path == "reused").sum()),
    }
    if "runbook_hits" in df:
        out["avg_runbook_hits"] = round(df.runbook_hits.mean(), 2)
    return out


def correct_sources(df: pd.DataFrame) -> dict:
    """Where the correct answers came from: the agent's own diagnosis, a reused agent fix, a reused human fix."""
    ok = df[df.agent_fix_correct.astype(bool)]
    reused = ok.path == "reused"
    return {"own_investigation": int((~reused).sum()),
            "reused_agent_fix": int((reused & ~ok.reused_human_fix.astype(bool)).sum()),
            "reused_human_fix": int((reused & ok.reused_human_fix.astype(bool)).sum())}


@app.command()
def main(meko: Path = typer.Option(None), baseline: Path = typer.Option(None)):
    meko = meko or newest("meko")
    baseline = baseline or newest("baseline")
    if not meko:
        raise SystemExit("no meko run found in results/runs")
    m = load(meko)
    summary = {"meko_run": meko.name, "meko": {k: agg(g) for k, g in m.groupby("kind")} | {"all": agg(m)}}
    reuse = m[m.path == "reused"]
    summary["cross_agent_reuse"] = int(reuse.cross_agent_reuse.sum())
    summary["reuse_of_human_fix"] = int(reuse.reused_human_fix.sum())
    # Independent of the keyword grader: did the reused record come from a ticket with the same root cause?
    prec_col = "reuse_rc_match" if "reuse_rc_match" in reuse else "agent_fix_correct"
    summary["reuse_precision"] = {"correct": int(reuse[prec_col].fillna(False).astype(bool).sum()),
                                  "reused": int(len(reuse)), "measured_by": prec_col}
    summary["guard_blocked"] = int(m.guard_blocked.sum()) if "guard_blocked" in m else None
    summary["meko_repeat_correct_sources"] = correct_sources(m[m.kind == "repeat"])
    if baseline:
        b = load(baseline)
        summary["baseline_run"] = baseline.name
        summary["baseline"] = {k: agg(g) for k, g in b.groupby("kind")} | {"all": agg(b)}

    lines = ["# Results: Never Solve It Twice", "",
             f"Meko run: `{meko.name}`" + (f" · Baseline run: `{baseline.name}`" if baseline else ""),
             "Model: local Ollama (cost $0; tokens are the cost proxy).", "",
             "Column notes:",
             "- **agent_correct**: the answer the agents produced (their own diagnosis, or a fix reused from memory) "
             "matched ground truth, before any human wrote a fix.",
             "- **solved_without_human**: closed by the agents with a correct fix; no human had to write one.",
             "- **avg_runbook_hits**: runbook snippets triage received (both modes should get the same context).",
             "- **avg_seconds** is wall time, including Meko network calls and per-step trace logging (meko mode "
             "only); **avg_llm_seconds** is model compute time.", ""]

    def table(title, rows):
        cols = [c for c in COLS if any(c in r for _, r in rows)]
        out = [f"### {title}", "", "| | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
        for name, r in rows:
            out.append(f"| {name} | " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
        return out + [""]

    lines += table("Meko: first-time vs repeat tickets", list(summary["meko"].items()))
    if baseline:
        lines += table("Repeat tickets: baseline (no memory) vs Meko shared memory",
                       [("baseline", summary["baseline"].get("repeat", {})),
                        ("meko", summary["meko"].get("repeat", {}))])
        lines += table("All tickets", [("baseline", summary["baseline"]["all"]), ("meko", summary["meko"]["all"])])
        br, mr = summary["baseline"].get("repeat"), summary["meko"].get("repeat")
        if br and mr:
            red = lambda a, c: f"{(1 - c / a):.0%}" if a else "n/a"
            src = summary["meko_repeat_correct_sources"]
            lines += ["### Headline (repeat tickets)", "",
                      f"- Tokens per ticket: **{red(br['avg_tokens'], mr['avg_tokens'])} fewer**",
                      f"- LLM calls per ticket: **{red(br['avg_llm_calls'], mr['avg_llm_calls'])} fewer**",
                      f"- LLM compute time per ticket: **{red(br['avg_llm_seconds'], mr['avg_llm_seconds'])} less**",
                      f"- Solved without a human: {br['solved_without_human']:.0%} → "
                      f"**{mr['solved_without_human']:.0%}**",
                      f"- Agent answer correct: {br['agent_correct']:.0%} → **{mr['agent_correct']:.0%}**. "
                      f"Of the Meko run's {sum(src.values())} correct repeat answers, {src['own_investigation']} came "
                      f"from the agent's own investigation, {src['reused_agent_fix']} from reusing a fix another agent "
                      f"found, and {src['reused_human_fix']} from reusing a fix a human wrote during an earlier "
                      f"escalation.",
                      f"- Human escalations: {br['human_escalations']} → **{mr['human_escalations']}**", ""]
    p = summary["reuse_precision"]
    lines += [f"- Cross-agent reuse (fix learned by one resolver, reused by the other): "
              f"**{summary['cross_agent_reuse']}**",
              f"- Repeats solved from a human-escalation fix: **{summary['reuse_of_human_fix']}**",
              f"- Reuse precision: **{p['correct']}/{p['reused']}** reused fixes came from a ticket with the same "
              f"ground-truth root cause (checked against ground truth, not the keyword grader).",
              ]
    if summary["guard_blocked"] is not None:
        lines.append(f"- Reuse guard vetoes (verifier said \"same problem\" but this account lacks the remembered "
                     f"signal): **{summary['guard_blocked']}**")
    lines.append("")

    per_rc = m.groupby(["root_cause", "kind"]).total_tokens.mean().unstack().round(0)
    lines += ["### Avg tokens per root cause (Meko run)", "", per_rc.to_markdown(), ""]

    (RESULTS / "RESULTS.md").write_text("\n".join(lines), encoding="utf-8")
    (RESULTS / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    app()
