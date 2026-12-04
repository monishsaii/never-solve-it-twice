"""Reviewer agent: checks a resolver's proposal against the evidence it gathered before anything is stored."""
from __future__ import annotations

from pydantic import BaseModel

from ..llm import LLM, Usage
from .common import ticket_text
from .resolver import Proposal

AGENT_ID = "reviewer-agent"


class Review(BaseModel):
    evidence_supports_fix: bool
    escalate_to_human: bool
    reason: str


SYSTEM = """You are the QA reviewer of the Parcelly support desk.
Check the proposed root cause and fix against the tool evidence. Approve only if a concrete log line or config value
from the evidence explains the customer's symptom AND the fix addresses that cause.
Escalate to a human if the evidence is generic, missing, or the fix is a guess. Answer in JSON."""


def review(llm: LLM, ticket: dict, prop: Proposal, calls: list[dict]) -> tuple[Review, Usage]:
    ev = "\n".join(f"- {c['tool']}({c['args']}) -> {c['result']}" for c in calls) or "(no tools were called)"
    user = (f"{ticket_text(ticket)}\n\nTOOL EVIDENCE:\n{ev}\n\nPROPOSAL:\nroot cause: {prop.root_cause}\n"
            f"fix: {prop.fix}\nclaimed evidence: {prop.evidence}\nresolver confidence: {prop.confidence}")
    return llm.structured([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                          Review, name="review",
                          default=Review(evidence_supports_fix=False, escalate_to_human=True,
                                         reason="review output invalid"))
