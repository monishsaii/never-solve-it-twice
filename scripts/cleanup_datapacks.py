"""List scratch eval datapacks (nst-*) and delete the ones you name. Meko free tier allows 10 datapacks.

  python scripts/cleanup_datapacks.py                    # list only
  python scripts/cleanup_datapacks.py nst-meko-abc123    # delete the named datapacks (irreversible)
"""
from __future__ import annotations

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from nst.config import USER_AGENT, settings  # noqa: E402

settings.require_meko()
h = {"Authorization": f"Bearer {settings.meko_api_key}", "User-Agent": USER_AGENT}
items = httpx.get(f"{settings.meko_api_url}/datapacks", params={"limit": 100}, headers=h).json()["data"]["items"]
targets = set(sys.argv[1:])
for d in items:
    name = d["datapack_name"]
    if name in targets:
        r = httpx.delete(f"{settings.meko_api_url}/datapacks/{d['datapack_id']}", headers=h)
        print(f"deleted {name}: {r.status_code}")
    else:
        print(f"{name:32} {d['created_at'][:16]}")
