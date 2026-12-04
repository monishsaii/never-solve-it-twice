"""Run the support desk over the synthetic ticket stream.

  python scripts/run.py --mode meko --auto-approve            # shared memory on
  python scripts/run.py --mode baseline --auto-approve        # same agents, no memory
  python scripts/run.py --mode meko --limit 5                 # interactive human gate
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
for _stream in (sys.stdout, sys.stderr):  # Windows consoles/pipes default to cp1252; progress lines use arrows
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from nst.agents.resolver import RESOLVER_IDS  # noqa: E402
from nst.config import RESULTS, settings  # noqa: E402
from nst.human import HumanGate  # noqa: E402
from nst.orchestrator import Desk, to_row  # noqa: E402
from nst.sim.world import tickets  # noqa: E402

app = typer.Typer(add_completion=False)
console = Console()


@app.command()
def main(
    mode: str = typer.Option("meko", help="meko | baseline"),
    limit: int = typer.Option(0, help="only the first N tickets (0 = all)"),
    auto_approve: bool = typer.Option(False, help="simulate the human gate with ground truth"),
    trace: bool = typer.Option(None, help="log every LLM step to Meko conversations (default: on for meko mode)"),
    offline: bool = typer.Option(False, help="DEV: use in-process fake instead of Meko"),
    tag: str = typer.Option("", help="suffix for the results file"),
    datapack: str = typer.Option("", help="datapack name (default MEKO_DATAPACK). 'fresh' = new datapack per run "
                                           "(paid tier; free tier allows only a few datapacks ever)"),
    guard: bool = typer.Option(True, help="deterministic signal check before reusing a fix (--no-guard to ablate)"),
):
    if mode not in ("meko", "baseline"):
        raise typer.BadParameter("mode must be 'meko' or 'baseline'", param_hint="--mode")
    if sys.platform == "win32":  # keep the machine awake during long evals (released when the process exits)
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    trace = (mode == "meko") if trace is None else trace
    if offline:
        from nst.offline import OfflineMeko
        meko = OfflineMeko()
        trace = False
    else:
        from nst.meko import MekoClient
        from nst.setup import prepare_datapack
        meko = MekoClient()
    desk = Desk(mode, meko, HumanGate(interactive=not auto_approve), trace=trace, use_guard=guard)
    if not offline:
        dp_name = f"nst-{desk.run_id}" if datapack == "fresh" else (datapack or settings.meko_datapack)
        prepare_datapack(meko, dp_name)
    out_dir = RESULTS / "runs"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{desk.run_id}{('-' + tag) if tag else ''}.jsonl"
    events_out = out.with_suffix(".events.jsonl")
    console.print(f"[bold]run {desk.run_id}[/] mode={mode} trace={trace} model={desk.llm.model} -> {out}")

    stream = tickets()[: limit or None]
    try:
        for i, t in enumerate(stream):
            agent = RESOLVER_IDS[i % len(RESOLVER_IDS)]
            try:
                rec = desk.handle(t, agent)
            except Exception as e:  # one failing ticket must not kill the run
                console.print(f"[red]{t['ticket_id']} failed: {e}[/]")
                with out.with_suffix(".errors.log").open("a", encoding="utf-8") as f:
                    f.write(f"{t['ticket_id']} {e!r}\n")
                continue
            row = to_row(rec)
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            with events_out.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ticket_id": rec.ticket_id, "events": rec.events}, default=str) + "\n")
            reuse = f" ← memory by {rec.memory_hit_author}" if rec.path == "reused" else ""
            console.print(
                f"{rec.ticket_id} {rec.root_cause} #{rec.occurrence} {agent:<10} "
                f"[{'green' if rec.path == 'reused' else 'yellow' if rec.path == 'investigated' else 'red'}]"
                f"{rec.path:<12}[/] tok={rec.total_tokens:>6} llm={rec.llm_calls} tools={rec.tool_steps} "
                f"{rec.wall_s:>5.1f}s correct={rec.agent_fix_correct}{reuse}")
    finally:
        meko.close()
    summarize(out)


def summarize(path: Path) -> None:
    import pandas as pd
    df = pd.read_json(path, lines=True)
    df["kind"] = df.occurrence.map(lambda o: "first" if o == 1 else "repeat")
    t = Table(title=f"{path.name}")
    for c in ("kind", "n", "avg tokens", "avg llm calls", "avg tool steps", "avg sec", "agent correct",
              "solved w/o human", "human touch"):
        t.add_column(c)
    for kind, g in df.groupby("kind"):
        t.add_row(kind, str(len(g)), f"{g.total_tokens.mean():.0f}", f"{g.llm_calls.mean():.1f}",
                  f"{g.tool_steps.mean():.1f}", f"{g.wall_s.mean():.1f}", f"{g.agent_fix_correct.mean():.0%}",
                  f"{g.solved_without_human.mean():.0%}", f"{g.human_touch.mean():.0%}")
    console.print(t)
    console.print(df.path.value_counts().to_dict())


if __name__ == "__main__":
    app()
