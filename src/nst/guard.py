"""Deterministic reuse guard: a remembered fix is applied only if this account shows the remembered signal.

The LLM verifier decides first; this check runs after it and can only veto. It compares the distinctive
tokens of the fix record's diagnostic signal (error codes, config keys, values) with what this account's
logs, config and regional service status actually contain. No LLM call, so it costs no tokens.

Calibrated on the evidence strings of earlier runs: at 0.25 it kept every correct reuse (58/58) and
vetoed 86% of wrong-root-cause pairings. It is a safety net under the verifier, not a classifier.
"""
from __future__ import annotations

import json
import re

from .sim.tools import check_service_status, get_config, get_logs, lookup_account

MIN_OVERLAP = 0.25

# Signals that only a human could see: nothing to check against the tools, so the guard abstains.
INVISIBLE = ("human diagnosis", "none", "symptom match", "")

_STOP = {"failed", "error", "request", "account", "config", "status", "none", "with", "from", "that", "this",
         "true", "false", "null", "value", "shows", "logs", "log", "show", "returned", "get_config", "get_logs"}


def tokens(text: str) -> set[str]:
    """Distinctive tokens: words of 4+ chars, or anything containing a digit or underscore (codes, keys)."""
    return {w for w in re.findall(r"[a-z0-9_.\-]+", text.lower())
            if (len(w) >= 4 or re.search(r"[\d_]", w)) and w not in _STOP}


def observe(account_id: str) -> str:
    """Everything the diagnostic tools say about this account (logs, config, regional status)."""
    acc = lookup_account(account_id)
    try:
        region = json.loads(acc)["region"]
    except (ValueError, KeyError, TypeError):
        region = ""
    return " ".join((get_logs(account_id), get_config(account_id), check_service_status(region)))


def signal_overlap(signal: str, observed: str) -> float | None:
    """Share of the signal's distinctive tokens present in `observed`; None if there is nothing to check."""
    if signal.strip().lower() in INVISIBLE:
        return None
    sig = tokens(signal)
    if not sig:
        return None
    return len(sig & tokens(observed)) / len(sig)


def check(signal: str, account_id: str, min_overlap: float = MIN_OVERLAP) -> tuple[bool, float | None]:
    """(allowed, overlap). Abstains (allowed=True, overlap=None) when the signal is not tool-visible."""
    ov = signal_overlap(signal, observe(account_id))
    return (ov is None or ov >= min_overlap), ov
