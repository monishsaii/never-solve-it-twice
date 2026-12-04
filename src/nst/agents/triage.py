"""Triage agent: reads the ticket plus Meko context and decides whether a known, approved fix applies."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from ..llm import LLM, Usage
from .common import Hit, fmt_hits, ticket_text, unit_interval

AGENT_ID = "triage-agent"

Category = Literal["webhooks", "api_auth", "rate_limits", "labels", "tracking", "pickups", "addresses",
                   "integrations", "sso", "imports", "billing", "platform", "other"]


class TriageDecision(BaseModel):
    category: Category
    symptom_summary: str = Field(description="one sentence, the customer's symptom in neutral terms")
    matched_memory_id: str | None = Field(
        description="label (M1, M2, ...) of the PAST RESOLVED ISSUE with the same symptom, else null")
    match_confidence: float = Field(description="0.0 to 1.0")
    reasoning: str

    norm_match_confidence = field_validator("match_confidence", mode="before")(lambda cls, v: unit_interval(v))


SYSTEM = """You are the triage agent of the Parcelly support desk.
Classify the ticket and check whether one of the PAST RESOLVED ISSUES (shared team memory) is the same problem.
Only match a past issue if the symptom clearly matches (same feature, same error behaviour). Different error = no match.
If a past issue matches, matched_memory_id MUST be its label (e.g. M1). If none matches, null. Answer in JSON."""


def triage(llm: LLM, ticket: dict, memories: list[Hit], kb: list[Hit]) -> tuple[TriageDecision, Usage]:
    # Small models copy long UUIDs unreliably, so candidates get short labels (M1, M2...) mapped back after.
    labels = {f"M{i + 1}": m for i, m in enumerate(memories)}
    past = "\n".join(f"[{k}] {' '.join(m.text.split())[:700]}" for k, m in labels.items()) or "(none)"
    user = (f"{ticket_text(ticket)}\n\nPAST RESOLVED ISSUES (answer with the label, e.g. M1):\n{past}\n\n"
            f"RELEVANT RUNBOOK SNIPPETS:\n{fmt_hits(kb, 400)}")
    d, u = llm.structured([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                          TriageDecision, name="triage",
                          default=TriageDecision(category="other", symptom_summary=ticket["subject"],
                                                 matched_memory_id=None, match_confidence=0.0,
                                                 reasoning="triage output invalid"))
    label = (d.matched_memory_id or "").strip().strip("[]").upper()
    hit = labels.get(label) or next((m for m in memories if m.id and m.id == d.matched_memory_id), None)
    if hit is None:
        d.matched_memory_id, d.match_confidence = None, 0.0
    else:
        d.matched_memory_id = hit.id
    return d, u
