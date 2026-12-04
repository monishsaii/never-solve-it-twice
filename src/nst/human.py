"""Human-in-the-loop gate. Only fixes a human approves (or writes) are ever saved to shared memory.

auto mode simulates the Tier-2 engineer with ground truth so evaluations are reproducible;
interactive mode prompts in the terminal.

Note on evaluation: in auto mode the simulated approver uses the same keyword check (`fix_matches`) that
scores answers. Reuse precision is therefore also measured independently, by comparing the ground-truth
root cause of the reused record's source ticket with this ticket's (see orchestrator `reuse_rc_match`).
"""
from __future__ import annotations

from dataclasses import dataclass

from rich.console import Console
from rich.prompt import Confirm, Prompt

from .sim.world import ground_truth, root_causes

HUMAN_ID = "human-tier2"
console = Console()


def fix_matches(ticket_id: str, text: str) -> bool:
    gt = ground_truth()[ticket_id]
    t = text.lower()
    return all(k.lower() in t for k in gt["keywords"])


@dataclass
class HumanGate:
    interactive: bool = False

    def approve(self, ticket: dict, root_cause: str, fix: str) -> bool:
        if self.interactive:
            console.rule(f"[bold yellow]Approval needed: {ticket['ticket_id']}")
            console.print(f"[dim]{ticket['body']}[/]\n[bold]Root cause:[/] {root_cause}\n[bold]Fix:[/] {fix}")
            return Confirm.ask("Approve and save to shared memory?", default=True)
        return fix_matches(ticket["ticket_id"], fix + " " + root_cause)

    def resolve(self, ticket: dict, attempted: str) -> tuple[str, str, str]:
        """Escalation: a human engineer supplies root cause, fix and the diagnostic signal they relied on.

        The signal is what later agents (and the reuse guard) check before applying this fix, so it comes from
        the human, not from the agent's failed attempt. 'human diagnosis' = nothing visible in the tools.
        """
        gt = ground_truth()[ticket["ticket_id"]]
        log = root_causes().get(gt["root_cause"], {}).get("log") or "human diagnosis"
        if self.interactive:
            console.rule(f"[bold red]Escalated: {ticket['ticket_id']}")
            console.print(f"[dim]{ticket['body']}[/]\nAgent tried: {attempted}")
            rc = Prompt.ask("Root cause", default=gt["title"])
            fix = Prompt.ask("Fix", default=gt["fix"])
            signal = Prompt.ask("Diagnostic signal (log line / config value, or 'human diagnosis')", default=log)
            return rc, fix, signal
        return gt["title"], gt["fix"], log
