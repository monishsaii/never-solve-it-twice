"""Per-ticket pipeline.

meko mode:     knowledgebase_search (runbooks + promoted fixes) -> triage
               -> [verify + guard -> reuse known fix | investigate -> review -> human gate]
               -> approved fix saved with memory_add + memory_promote. Every LLM call traced to a Meko conversation.
baseline mode: identical agents and runbooks, but fix records are never read or written
               (every ticket is solved from scratch).
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Literal

from rich.console import Console

from . import guard
from .agents import resolver as R
from .agents import reviewer as V
from .agents import triage as T
from .agents.common import Hit, fmt_hits, normalize_hits
from .human import HUMAN_ID, HumanGate, fix_matches
from .llm import LLM, LLMResult, Usage
from .sim.world import ground_truth

console = Console()
Mode = Literal["meko", "baseline"]
MATCH_THRESHOLD = 0.7
# Runbooks and promoted fixes live in the same knowledge base, and Meko reranks and cuts results at a relevance
# floor. With one mixed query, fix records (including earlier runs' records in the shared datapack) can take
# every slot and leave triage with no runbook at all. So retrieval makes two targeted searches: one steered at
# runbook sections, one steered (by keyword) at this run's fix records. Baseline makes only the runbook search.
SEARCH_LIMIT = 30
RUNBOOK_QUERY = "Parcelly Runbook section: {q}"
FIX_QUERY = "RESOLVED SUPPORT ISSUE Run: {run} {q}"
RUNBOOK_K = 3
TOOL_RUNBOOK_K = 2
MAX_CANDIDATES = 4


@dataclass
class TicketRecord:
    run_id: str
    mode: str
    ticket_id: str
    root_cause: str
    occurrence: int
    agent: str
    path: str = ""                 # reused | investigated | escalated
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    tool_steps: int = 0            # diagnostic tool calls made by the LLM agents
    wall_s: float = 0.0
    llm_s: float = 0.0
    meko_calls: int = 0
    runbook_hits: int = 0          # runbook snippets given to triage (retrieval fairness check)
    memory_candidates: int = 0     # fix records from this run offered to triage
    memory_hit_id: str | None = None
    memory_hit_author: str | None = None
    reuse_source_ticket: str | None = None
    cross_agent_reuse: bool = False
    reused_human_fix: bool = False    # the reused fix was written by a human during an earlier escalation
    reuse_rc_match: bool | None = None  # ground truth: source ticket has the same root cause (independent check)
    guard_overlap: float | None = None
    guard_blocked: bool = False       # verifier said "same", but the account doesn't show the remembered signal
    agent_fix_correct: bool = False   # the answer the agents produced (own or reused) matched ground truth
    own_diagnosis_correct: bool | None = None  # investigate path only: the agent's own diagnosis was right
    solved_without_human: bool = False  # closed by the agents (reuse or approved investigation), correct fix
    human_touch: bool = False         # a human had to write the fix (escalation or rejected proposal)
    stored_memory_id: str | None = None
    rejected_fix: bool = False
    conversation_id: str | None = None
    root_cause_text: str = ""
    fix_text: str = ""
    customer_reply: str = ""
    events: list = field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class Desk:
    def __init__(self, mode: Mode, meko, gate: HumanGate, llm: LLM | None = None, trace: bool = True,
                 run_id: str | None = None, use_guard: bool = True):
        self.mode = mode
        self.meko = meko
        self.gate = gate
        self.llm = llm or LLM()
        self.trace = trace
        self.use_guard = use_guard
        self.run_id = run_id or f"{mode}-{uuid.uuid4().hex[:6]}"
        self._conv: str | None = None
        self.llm.on_call = self._log_llm_call

    # -------------------------------------------------------------- tracing into Meko
    def _log_llm_call(self, name: str, res: LLMResult) -> None:
        if not (self.trace and self._conv):
            return  # baseline: no per-step turn logging (saves free-tier quota)
        agent = name.split(".")[0]
        try:
            out = res.message.content or ""
            if res.message.tool_calls:
                out += " " + json.dumps([{"tool": t.function.name, "args": t.function.arguments}
                                         for t in res.message.tool_calls])
            msg = self.meko.conversation_add_message(
                conversation_id=self._conv, agent_id=agent, input=res.raw_input[:4000], output=out[:4000],
                metadata={"step": name, "latency_s": round(res.usage.seconds, 2), "run_id": self.run_id})
            mid = (msg.get("id") or msg.get("message_id")) if isinstance(msg, dict) else None
            self.meko.track_token_usage(conversation_id=self._conv, name=name,
                                        input_tokens=res.usage.input_tokens, output_tokens=res.usage.output_tokens,
                                        model=self.llm.model, message_id=mid)
        except Exception as e:  # tracing must never break the desk
            console.print(f"[dim red]trace error: {e}[/]")

    def _ev(self, rec: TicketRecord, kind: str, **data) -> None:
        rec.events.append({"t": round(time.perf_counter() - self._t0, 2), "kind": kind, **data})

    # -------------------------------------------------------------- retrieval
    def _kb(self, query: str) -> list[Hit]:
        return normalize_hits(self.meko.kb_search(query=query, limit=SEARCH_LIMIT, conversation_id=self._conv),
                              "knowledge_base")

    def find_runbooks(self, query: str, k: int = RUNBOOK_K) -> list[Hit]:
        """Runbook sections only; fix records are dropped in both modes."""
        return [h for h in self._kb(RUNBOOK_QUERY.format(q=query)) if not is_fix_record(h)][:k]

    def find_fixes(self, query: str) -> list[Hit]:
        """This run's approved fix records (meko mode only).

        Only fixes tagged with this run id count: on the free tier all runs share one datapack and promoted
        fixes can't be deleted through the API, so each evaluation starts from zero memory.
        """
        if self.mode != "meko":
            return []
        hits = self._kb(FIX_QUERY.format(run=self.run_id, q=query))
        return _dedupe([h for h in hits if MARK in h.text and parse_memory(h.text).get("run") == self.run_id])

    def _runbook_tool(self, q: str) -> str:
        return fmt_hits(self.find_runbooks(q, TOOL_RUNBOOK_K), 600)

    # -------------------------------------------------------------- pipeline
    def handle(self, ticket: dict, agent: str) -> TicketRecord:
        gt = ground_truth()[ticket["ticket_id"]]
        rec = TicketRecord(self.run_id, self.mode, ticket["ticket_id"], gt["root_cause"], gt["occurrence"], agent)
        self._t0 = time.perf_counter()
        meko_before = sum(self.meko.calls.values())
        usage = Usage()
        # Meko requires a conversation for search/memory calls (trace nesting), in both modes.
        c = self.meko.conversation_create(agent_id=agent, title=f"{ticket['ticket_id']} {ticket['subject']}",
                                          run_id=self.run_id,
                                          metadata={"ticket_id": ticket["ticket_id"], "mode": self.mode})
        self._conv = rec.conversation_id = _id(c)

        # 1. Context retrieval: runbooks (both modes) + this run's approved fixes (meko mode).
        query = f"{ticket['subject']}. {ticket['body']}"
        kb = self.find_runbooks(query)
        memories = self.find_fixes(query)
        rec.runbook_hits, rec.memory_candidates = len(kb), len(memories)
        self._ev(rec, "context", memories=[m.id for m in memories], kb=len(kb))

        # 2. Triage
        decision, u = T.triage(self.llm, ticket, memories, kb)
        usage.add(u)
        self._ev(rec, "triage", **decision.model_dump())

        prop = None
        matched = next((m for m in memories if m.id == decision.matched_memory_id), None)

        # 3a. Reuse a known, human-approved fix: LLM verification, then the deterministic guard.
        if matched and decision.match_confidence >= MATCH_THRESHOLD:
            known = parse_memory(matched.text)
            ver, u, calls = R.apply_known(self.llm, agent, ticket, matched)
            usage.add(u)
            rec.tool_steps += len(calls)
            allowed, overlap = (guard.check(known.get("diagnostic signal", ""), ticket["account_id"])
                                if self.use_guard and ver.same_root_cause else (True, None))
            rec.guard_overlap = None if overlap is None else round(overlap, 2)
            self._ev(rec, "apply_known", same_root_cause=ver.same_root_cause, evidence=ver.evidence, calls=calls,
                     source_ticket=known.get("ticket"), guard_overlap=rec.guard_overlap, guard_allowed=allowed)
            if ver.same_root_cause and allowed:
                # the fix is reused verbatim from shared memory; the agent only verified it
                prop = R.Proposal(root_cause=known.get("root cause", ""), fix=known.get("fix", matched.text),
                                  evidence=ver.evidence, customer_reply=ver.customer_reply, confidence=1.0,
                                  needs_human=False)
                rec.path = "reused"
                rec.memory_hit_id = matched.id
                rec.memory_hit_author = known.get("resolved by") or (matched.metadata or {}).get("author_agent")
                rec.reuse_source_ticket = known.get("ticket")
                rec.cross_agent_reuse = rec.memory_hit_author in R.RESOLVER_IDS and rec.memory_hit_author != agent
                rec.reused_human_fix = rec.memory_hit_author == HUMAN_ID
                src = ground_truth().get(rec.reuse_source_ticket or "")
                rec.reuse_rc_match = bool(src) and src["root_cause"] == gt["root_cause"]
            elif ver.same_root_cause:
                rec.guard_blocked = True

        # 3b. Investigate from scratch
        if prop is None:
            p, u, calls = R.investigate(self.llm, agent, ticket, kb, kb_search=self._runbook_tool)
            usage.add(u)
            rec.tool_steps += len(calls)
            self._ev(rec, "investigate", calls=calls, proposal=p.model_dump())
            rv, u = V.review(self.llm, ticket, p, calls)
            usage.add(u)
            self._ev(rec, "review", **rv.model_dump())
            prop = p
            rec.agent_fix_correct = rec.own_diagnosis_correct = fix_matches(ticket["ticket_id"],
                                                                            p.fix + " " + p.root_cause)
            approved = (not rv.escalate_to_human and rv.evidence_supports_fix and not p.needs_human
                        and self.gate.approve(ticket, p.root_cause, p.fix))
            if approved:
                rec.path = "investigated"
                author, source = agent, "agent"
            else:
                rec.rejected_fix = not (rv.escalate_to_human or p.needs_human)
                rc_text, fix_text, signal = self.gate.resolve(ticket, f"{p.root_cause} / {p.fix}")
                prop = p.model_copy(update={"root_cause": rc_text, "fix": fix_text, "evidence": signal})
                rec.path, rec.human_touch = "escalated", True
                author, source = HUMAN_ID, "human"
                self._ev(rec, "human_fix", root_cause=rc_text, fix=fix_text, signal=signal)

            # 4. Save the approved fix to shared memory (meko mode only)
            if self.mode == "meko":
                text = memory_text(ticket, decision.symptom_summary, decision.category, prop, author, self.run_id)
                meta = {"ticket_id": ticket["ticket_id"], "author_agent": author, "source": source,
                        "category": decision.category, "approved_by": HUMAN_ID, "run_id": self.run_id}
                res = self.meko.memory_add(text=text, agent_id=author, metadata=meta,
                                           conversation_id=self._conv, run_id=self.run_id)
                mids = _ids(res)
                if mids:
                    try:
                        self.meko.memory_promote(memory_ids=mids, conversation_id=self._conv)
                    except Exception as e:
                        self._ev(rec, "promote_error", error=str(e)[:200])
                rec.stored_memory_id = mids[0] if mids else "stored"
                self._ev(rec, "memory_add", memory_ids=mids, author=author)
        else:
            rec.agent_fix_correct = fix_matches(ticket["ticket_id"], prop.fix + " " + prop.root_cause)

        rec.solved_without_human = rec.path in ("reused", "investigated") and rec.agent_fix_correct
        rec.root_cause_text, rec.fix_text, rec.customer_reply = prop.root_cause, prop.fix, prop.customer_reply
        rec.llm_calls, rec.input_tokens, rec.output_tokens = usage.calls, usage.input_tokens, usage.output_tokens
        rec.llm_s = round(usage.seconds, 2)
        rec.wall_s = round(time.perf_counter() - self._t0, 2)
        rec.meko_calls = sum(self.meko.calls.values()) - meko_before
        if self._conv:
            try:
                self.meko.conversation_update(conversation_id=self._conv, agent_id=agent,
                                              metadata={"path": rec.path, "tokens": rec.total_tokens,
                                                        "tool_steps": rec.tool_steps, "ticket_id": rec.ticket_id})
            except Exception:
                pass
        return rec


MARK = "RESOLVED SUPPORT ISSUE"
_FIELDS = ("Run", "Ticket", "Resolved by", "Approved by", "Symptom", "Customer wording", "Diagnostic signal",
           "Root cause", "Fix")


def memory_text(ticket: dict, symptom: str, category: str, p: R.Proposal, author: str, run_id: str) -> str:
    # Provenance lives in the text itself: promoted memories move to shared knowledge and drop metadata.
    return (f"{MARK} ({category})\n"
            f"Run: {run_id}\n"
            f"Ticket: {ticket['ticket_id']}\n"
            f"Resolved by: {author}\n"
            f"Approved by: {HUMAN_ID}\n"
            f"Symptom: {symptom}\n"
            f"Customer wording: \"{ticket['body']}\"\n"
            f"Diagnostic signal: {p.evidence}\n"
            f"Root cause: {p.root_cause}\n"
            f"Fix: {p.fix}")


def is_fix_record(h: Hit) -> bool:
    """A promoted memory (fix record or Meko auto-extracted learning), as opposed to a runbook section."""
    return MARK in h.text or (h.metadata or {}).get("source") == "memory" or h.source == "memory"


def parse_memory(text: str) -> dict:
    """Parse a fix record; tolerant of promoted KB chunks where newlines were flattened."""
    out = {}
    alt = "|".join(re.escape(f) for f in _FIELDS)
    for key in _FIELDS:
        m = re.search(rf"{re.escape(key)}:\s*(.*?)(?=\s*(?:{alt}):|$)", text, re.S)
        if m:
            out[key.lower()] = m.group(1).strip()
    return out


def _dedupe(hits: list[Hit]) -> list[Hit]:
    seen, out = set(), []
    for h in hits:
        key = parse_memory(h.text).get("ticket") or h.text[:80]
        if key not in seen:
            seen.add(key)
            out.append(h)
    return out[:MAX_CANDIDATES]


def _id(res) -> str | None:
    if isinstance(res, dict):
        for k in ("id", "conversation_id"):
            if res.get(k):
                return str(res[k])
        for v in res.values():
            if isinstance(v, dict):
                r = _id(v)
                if r:
                    return r
    return None


def _ids(res) -> list[str]:
    hits = normalize_hits(res, "memory")
    ids = [h.id for h in hits if h.id]
    if not ids:
        one = _id(res) if isinstance(res, dict) else None
        if one:
            ids = [one]
    return ids


def to_row(rec: TicketRecord) -> dict:
    d = asdict(rec)
    d["total_tokens"] = rec.total_tokens
    d.pop("events")
    return d
