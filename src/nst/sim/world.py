"""Simulated Parcelly backend that the diagnostic tools read from."""
from __future__ import annotations

import json
from functools import lru_cache

from ..config import DATA


@lru_cache
def world() -> dict:
    return json.loads((DATA / "world.json").read_text(encoding="utf-8"))


def tickets() -> list[dict]:
    lines = (DATA / "tickets.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(l) for l in lines if l.strip()]


@lru_cache
def ground_truth() -> dict:
    return json.loads((DATA / "ground_truth.json").read_text(encoding="utf-8"))


@lru_cache
def root_causes() -> dict:
    return json.loads((DATA / "root_causes.json").read_text(encoding="utf-8"))
