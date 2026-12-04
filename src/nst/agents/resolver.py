"""Resolver agents (tier-1). Investigate with diagnostic tools, or confirm and apply a known fix from memory."""
from __future__ import annotations

import json
from typing import Callable

from pydantic import BaseModel, Field, field_validator

from ..llm import LLM, Usage, dumps
from ..sim.tools import DIAGNOSTICS
from .common import unit_interval, Hit, fmt_hits, ticket_text

RESOLVER_IDS = ["resolver-a", "resolver-b"]


class Proposal(BaseModel):
    root_cause: str
    fix: str = Field(description="concrete steps for the customer / support team")
    evidence: str = Field(description="exact log line or config value that proves the root cause, or 'none'")
    customer_reply: str
    confidence: float = Field(description="0.0 to 1.0")

    norm_confidence = field_validator("confidence", mode="before")(lambda cls, v: unit_interval(v))

    needs_human: bool = Field(description="true if the evidence does not explain the problem")


class Verification(BaseModel):
    """Result of checking that a remembered fix applies to this account."""
    same_root_cause: bool = Field(description="true if the tool results show the SAME problem as the known fix "
                                              "(same error / config value). It does NOT mean the fix was already applied.")
    evidence: str = Field(description="the log line / config value you saw, or 'symptom match'")
    customer_reply: str


INVESTIGATE = """You are {agent}, a tier-1 support engineer at Parcelly (shipping labels & tracking SaaS).
Find the root cause using the diagnostic tools (logs, config, account, service status) and the runbook.
Call tools one at a time. Be efficient: stop as soon as the evidence explains the symptom.
Never invent features or settings that are not in the runbook or the data. If nothing explains it, say so."""

APPLY_KNOWN = """You are {agent}, a tier-1 support engineer at Parcelly.
A teammate already solved this kind of issue. The KNOWN FIX below was approved by a human engineer and stored in
shared team memory. Your only job: check that THIS account shows the same diagnostic signal (same error / config value),
using at most one or two diagnostic calls.
Decide ONLY on whether the signal is present. Do NOT re-diagnose and do NOT second-guess the approved root cause:
some root causes are only known to humans and are invisible in the tools.
If the known fix's diagnostic signal is 'human diagnosis' or not visible in tools, decide from the symptom alone.
same_root_cause=true means: this customer has the same problem, so the known fix should be applied to them."""


FINAL = """Now write your conclusion as JSON. Use only evidence you actually saw in tool results."""


def _run_tools(llm: LLM, messages: list[dict], max_steps: int, name: str,
               extra_tools: dict[str, Callable[..., str]] | None = None,
               only: tuple[str, ...] | None = None) -> tuple[list[dict], Usage, list[dict]]:
    tools = {k: v for k, v in DIAGNOSTICS.items() if not only or k in only}
    tools.update(extra_tools or {})
    usage = Usage()
    calls: list[dict] = []
    for _ in range(max_steps):
        res = llm.chat(messages, tools=list(tools.values()), name=name)
        usage.add(res.usage)
        msg = res.message
        messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": msg.tool_calls or []})
        if not msg.tool_calls:
            break
        for tc in msg.tool_calls:
            fn = tools.get(tc.function.name)
            args = tc.function.arguments or {}
            try:
                out = fn(**args) if fn else f"unknown tool {tc.function.name}"
            except TypeError as e:
                out = f"bad arguments: {e}"
            calls.append({"tool": tc.function.name, "args": args, "result": dumps(out, 600)})
            messages.append({"role": "tool", "content": dumps(out, 1200), "tool_name": tc.function.name})
    return messages, usage, calls


def _conclude(llm: LLM, messages: list[dict], name: str, schema=Proposal):
    # Drop tool_calls payloads for the structured pass (keeps prompt compact & valid for format=).
    compact = []
    for m in messages:
        if m["role"] == "tool":
            compact.append({"role": "user", "content": f"[tool result {m.get('tool_name')}]\n{m['content']}"})
        elif m["role"] == "assistant":
            tc = m.get("tool_calls") or []
            desc = "; ".join(f"called {t.function.name}({json.dumps(t.function.arguments)})" for t in tc)
            compact.append({"role": "assistant", "content": (m["content"] or "") + (f" [{desc}]" if desc else "")})
        else:
            compact.append(m)
    compact.append({"role": "user", "content": FINAL})
    if schema is Verification:
        default = Verification(same_root_cause=False, evidence="verification output invalid", customer_reply="")
    else:
        default = Proposal(root_cause="undetermined", fix="escalate to tier-2", evidence="none", customer_reply="",
                           confidence=0.0, needs_human=True)
    return llm.structured(compact, schema, name=name + ".conclude", default=default)


def investigate(llm: LLM, agent: str, ticket: dict, kb: list[Hit],
                kb_search: Callable[[str], str] | None = None, max_steps: int = 6):
    extra = {}
    if kb_search:
        def search_runbook(query: str) -> str:
            """Search the Parcelly support runbooks (knowledge base).

            Args:
                query: what to look up
            """
            return kb_search(query)
        extra["search_runbook"] = search_runbook
    msgs = [
        {"role": "system", "content": INVESTIGATE.format(agent=agent)},
        {"role": "user", "content": f"{ticket_text(ticket)}\n\nRUNBOOK SNIPPETS:\n{fmt_hits(kb, 600)}"},
    ]
    msgs, u1, calls = _run_tools(llm, msgs, max_steps, f"{agent}.investigate", extra)
    prop, u2 = _conclude(llm, msgs, f"{agent}.investigate")
    u1.add(u2)
    return prop, u1, calls


def apply_known(llm: LLM, agent: str, ticket: dict, memory: Hit, max_steps: int = 2):
    msgs = [
        {"role": "system", "content": APPLY_KNOWN.format(agent=agent)},
        {"role": "user", "content": f"{ticket_text(ticket)}\n\nKNOWN FIX [{memory.id}]:\n{memory.text}"},
    ]
    msgs, u1, calls = _run_tools(llm, msgs, max_steps, f"{agent}.apply_known", only=("get_logs", "get_config"))
    ver, u2 = _conclude(llm, msgs, f"{agent}.apply_known", schema=Verification)
    u1.add(u2)
    return ver, u1, calls
