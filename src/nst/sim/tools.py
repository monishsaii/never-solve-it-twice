"""Diagnostic tools exposed to resolver agents (deterministic, backed by data/world.json)."""
from __future__ import annotations

import json
from typing import Callable

from .world import world


def lookup_account(account_id: str) -> str:
    """Look up a customer account: company, plan and region.

    Args:
        account_id: Parcelly account id, e.g. ACC-1001
    """
    acc = world()["accounts"].get(account_id)
    if not acc:
        return f"no account {account_id}"
    return json.dumps({k: acc[k] for k in ("account_id", "company", "plan", "region")})


def get_logs(account_id: str) -> str:
    """Fetch the most recent error and event log lines for an account.

    Args:
        account_id: Parcelly account id, e.g. ACC-1001
    """
    acc = world()["accounts"].get(account_id)
    return "\n".join(acc["logs"]) if acc else f"no account {account_id}"


def get_config(account_id: str) -> str:
    """Fetch the account's settings (webhooks, api keys, carriers, locations, integrations, billing...).

    Args:
        account_id: Parcelly account id, e.g. ACC-1001
    """
    acc = world()["accounts"].get(account_id)
    return json.dumps(acc["config"]) if acc else f"no account {account_id}"


def check_service_status(region: str) -> str:
    """Check Parcelly platform status for a region (us-east, eu-west, ap-south).

    Args:
        region: region name
    """
    return json.dumps(world()["service_status"].get(region, {"status": "unknown region"}))


DIAGNOSTICS: dict[str, Callable[..., str]] = {
    f.__name__: f for f in (lookup_account, get_logs, get_config, check_service_status)
}
