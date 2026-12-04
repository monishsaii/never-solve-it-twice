"""Fast unit tests for the deterministic parts of the desk (no LLM, no network).

  python -m pytest -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nst import guard  # noqa: E402
from nst.agents.common import Hit, normalize_hits, unit_interval  # noqa: E402
from nst.agents.resolver import Proposal  # noqa: E402
from nst.human import HumanGate, fix_matches  # noqa: E402
from nst.orchestrator import MARK, Desk, is_fix_record, memory_text, parse_memory  # noqa: E402
from nst.sim.world import ground_truth, root_causes, tickets  # noqa: E402

TICKET = {"ticket_id": "T-2001", "account_id": "ACC-1001", "company": "Bloom & Twig", "channel": "email",
          "subject": "SSO broken", "body": "Our team can't log in with SSO, we get error SAML-17."}


def _record(run="meko-abc123", ticket=TICKET, author="resolver-a"):
    p = Proposal(root_cause="IdP clock skew", fix="Set allowed clock skew to 120s", evidence="saml_error SAML-17",
                 customer_reply="", confidence=0.9, needs_human=False)
    return memory_text(ticket, "SSO login fails", "sso", p, author, run)


def _account_for(rc: str) -> str:
    by_id = {t["ticket_id"]: t for t in tickets()}
    return next(by_id[tid]["account_id"] for tid, g in ground_truth().items() if g["root_cause"] == rc)


# ------------------------------------------------------------------ fix records
def test_memory_roundtrip():
    rec = parse_memory(_record())
    assert rec["run"] == "meko-abc123"
    assert rec["ticket"] == "T-2001"
    assert rec["resolved by"] == "resolver-a"
    assert rec["diagnostic signal"] == "saml_error SAML-17"
    assert rec["fix"] == "Set allowed clock skew to 120s"


def test_memory_parse_survives_flattened_newlines():
    # promoted KB chunks sometimes come back with newlines collapsed to spaces
    rec = parse_memory(" ".join(_record().split()))
    assert rec["run"] == "meko-abc123"
    assert rec["root cause"] == "IdP clock skew"
    assert rec["fix"] == "Set allowed clock skew to 120s"


def test_is_fix_record():
    assert is_fix_record(Hit("1", _record(), "knowledge_base"))
    assert is_fix_record(Hit("2", "ticket T-2008 was received", "knowledge_base", metadata={"source": "memory"}))
    assert not is_fix_record(Hit("3", "Section: Parcelly Runbook: SSO", "knowledge_base"))


# ------------------------------------------------------------------ helpers
@pytest.mark.parametrize("raw,want", [(0.8, 0.8), (95, 0.95), ("0.5", 0.5), (250, 1.0), (-1, 0.0), ("x", 0.0)])
def test_unit_interval(raw, want):
    assert unit_interval(raw) == pytest.approx(want)


def test_normalize_meko_kb_result():
    res = {"count": 2, "results": [
        {"id": "a", "chunk_text": "Section: Parcelly Runbook: SSO", "rerank_score": 0.9, "match_type": "hybrid"},
        {"id": "b", "chunk_text": _record(), "rerank_score": 0.8,
         "metadata_filters": {"source": "memory", "agent_id": "resolver-a"}},
    ]}
    hits = normalize_hits(res, "knowledge_base")
    assert [h.id for h in hits] == ["a", "b"]
    assert hits[0].score == pytest.approx(0.9)
    assert hits[1].metadata["source"] == "memory"
    assert [is_fix_record(h) for h in hits] == [False, True]


def test_fix_matches_uses_all_keywords():
    tid = next(t for t, g in ground_truth().items() if g["root_cause"] == "RC02")  # keywords: api key, expired
    assert fix_matches(tid, "Generate a new API key; the old one EXPIRED")
    assert not fix_matches(tid, "Generate a new API key")


def test_auto_human_supplies_signal():
    rc8 = next(t for t, g in ground_truth().items() if g["root_cause"] == "RC08")
    rc12 = next(t for t, g in ground_truth().items() if g["root_cause"] == "RC12")
    _, _, sig = HumanGate().resolve({"ticket_id": rc8}, "")
    assert "SAML-17" in sig
    _, _, sig = HumanGate().resolve({"ticket_id": rc12}, "")
    assert sig == "human diagnosis"  # billing currency lock leaves no log line


# ------------------------------------------------------------------ reuse guard
@pytest.mark.parametrize("rc", [rc for rc, spec in root_causes().items() if spec["log"]])
def test_guard_allows_same_root_cause(rc):
    allowed, overlap = guard.check(root_causes()[rc]["log"], _account_for(rc))
    assert allowed and overlap is not None and overlap >= guard.MIN_OVERLAP


@pytest.mark.parametrize("remembered,actual", [("RC01", "RC02"), ("RC02", "RC01"), ("RC05", "RC10"),
                                               ("RC11", "RC04"), ("RC08", "RC09")])
def test_guard_vetoes_lookalike_root_cause(remembered, actual):
    allowed, _ = guard.check(root_causes()[remembered]["log"], _account_for(actual))
    assert not allowed


@pytest.mark.parametrize("signal", ["human diagnosis", "none", "", "symptom match"])
def test_guard_abstains_on_invisible_signal(signal):
    assert guard.check(signal, _account_for("RC12")) == (True, None)


# ------------------------------------------------------------------ retrieval
class FakeMeko:
    """Returns whatever the 'index' holds, ignoring the query, like a crowded datapack would."""

    def __init__(self, results):
        self.results = results
        self.calls = {}
        self.queries = []

    def kb_search(self, query, limit=10, **_):
        self.queries.append(query)
        return {"results": self.results, "count": len(self.results)}


def _desk(mode, results):
    return Desk(mode, FakeMeko(results), HumanGate(), llm=_NoLLM(), run_id=f"{mode}-run1")


class _NoLLM:
    """Retrieval tests never reach the model."""
    on_call = None


CROWDED = [
    {"id": "old", "chunk_text": _record(run="meko-older"), "metadata_filters": {"source": "memory"}},
    {"id": "mine", "chunk_text": _record(run="meko-run1"), "metadata_filters": {"source": "memory"}},
    {"id": "auto", "chunk_text": "ticket T-2001 was received from Bloom & Twig", "metadata_filters": {"source": "memory"}},
    {"id": "rb1", "chunk_text": "Section: Parcelly Runbook: Account, SSO and billing > SSO"},
]


def test_meko_mode_sees_only_its_own_fix_records():
    d = _desk("meko", CROWDED)
    assert [h.id for h in d.find_fixes("sso")] == ["mine"]
    assert [h.id for h in d.find_runbooks("sso")] == ["rb1"]
    assert "meko-run1" in d.meko.queries[0]  # fix query is steered at this run's records


def test_baseline_never_sees_fix_records():
    d = _desk("baseline", CROWDED)
    assert d.find_fixes("sso") == []
    assert [h.id for h in d.find_runbooks("sso")] == ["rb1"]
    assert d.meko.queries == ["Parcelly Runbook section: sso"]  # baseline makes no fix search


def test_duplicate_fix_records_are_collapsed():
    dup = [{"id": f"m{i}", "chunk_text": _record(run="meko-run1")} for i in range(3)]
    assert len(_desk("meko", dup).find_fixes("sso")) == 1


def test_record_marker_constant():
    assert _record().startswith(MARK)
