"""Datapack provisioning: find or create a datapack and load the Parcelly runbooks into its knowledge base.

By default all runs share one datapack (the free tier caps how many datapacks can ever be created), and each
run only reuses fix records tagged with its own run id. `run.py --datapack fresh` gives a run its own datapack.
"""
from __future__ import annotations

import time

from rich.console import Console

from .config import DATA
from .meko import MekoClient

console = Console()


def prepare_datapack(m: MekoClient, name: str) -> str:
    dp = m.ensure_datapack(name)
    console.print(f"datapack [bold]{name}[/] = {dp}")
    existing = [d.get("document_name") or d.get("filename") or d.get("name") or "" for d in m.kb_documents()]
    pending = []
    for doc in sorted((DATA / "kb").glob("*.md")):
        if any(e.endswith("/" + doc.name) or e == doc.name for e in existing):
            continue
        info = m.kb_upload(doc)
        pending.append((doc.name, info.get("status_url")))
    for fname, status_url in pending:
        state = None
        for _ in range(60):
            if not status_url:
                break
            st = m.kb_status(status_url)
            state = st.get("status") or st.get("state")
            if state in ("completed", "failed", "abandoned", "oversized"):
                break
            time.sleep(2)
        console.print(f"  kb: {fname} -> {state}")
    return dp
