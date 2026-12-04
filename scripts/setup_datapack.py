"""Create (or reuse) the Meko datapack and upload the Parcelly runbooks into its knowledge base.

  python scripts/setup_datapack.py            # create + upload missing docs
  python scripts/setup_datapack.py --reset    # also delete all stored memories (fresh eval)
  python scripts/setup_datapack.py --probe    # list MCP tools + schemas (debug)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import typer
from rich.console import Console

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from nst.config import DATA, settings  # noqa: E402
from nst.meko import MekoClient  # noqa: E402
from nst.setup import prepare_datapack  # noqa: E402

console = Console()
app = typer.Typer(add_completion=False)


@app.command()
def main(reset: bool = False, probe: bool = False, name: str = typer.Option(None, help="datapack name")):
    with MekoClient() as m:
        if probe:
            for t in m.list_tools():
                console.print(f"[bold]{t['name']}[/] {json.dumps(t['schema'].get('properties', {}))[:400]}")
            return
        prepare_datapack(m, name or settings.meko_datapack)

        if reset:
            res = m.memory_delete_all()
            console.print(f"memories reset: {str(res)[:200]}")
        console.print(f"memories in datapack: {len(_items(m.memory_get_all(page_size=100)))}")


def _items(res):
    from nst.agents.common import normalize_hits
    return normalize_hits(res, "memory")


if __name__ == "__main__":
    app()
